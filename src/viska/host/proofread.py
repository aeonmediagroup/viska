"""Async proofreading for host requests, on the core provider classes.

The Qt-bound ProofreadController is not used. Provider, model and API key come
from the host's own settings and keyring. ``host_proofread_provider`` picks
the provider: ``auto`` is Ollama Cloud when its key is in the keyring, else the
app's own proofreading settings (target ``cloud``: the configured cloud
provider, ``local``: local Ollama); ``ollama_cloud`` and ``local`` force one.
Only exception types are logged, never text or response bodies.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from viska.core import secrets
from viska.core.proofread import PROOFREAD_PROVIDERS
from viska.core.proofread.ollama import DEFAULT_BASE_URL as LOCAL_OLLAMA_URL
from viska.core.settings import SettingsService

log = logging.getLogger("viska.host")

PROOFREAD_LEVEL = "intuitive"
OLLAMA_CLOUD_ID = "ollama-cloud"
LOCAL_OLLAMA_ID = "ollama"
REACHABILITY_TIMEOUT_S = 1.0
REACHABILITY_TTL_S = 30.0


class ProofreadTimeout(Exception):
    pass


class ProofreadFailed(Exception):
    pass


class Proofreader(Protocol):
    @property
    def available(self) -> bool: ...

    async def proofread(self, text: str, language: str, timeout: float) -> str: ...


def prompt_language(lang: str | None) -> str:
    """Whisper language to prompt language. Auto-detect uses the Swedish prompt
    (both prompts tell the model to keep the input language)."""
    if lang is None:
        return "sv"
    return lang if lang in ("sv", "en") else "en"


def ollama_reachable() -> bool:
    """Is a local Ollama answering on localhost:11434?"""
    try:
        return httpx.get(
            f"{LOCAL_OLLAMA_URL}/api/version", timeout=REACHABILITY_TIMEOUT_S
        ).status_code == 200
    except httpx.HTTPError:
        return False


class CachedProbe:
    """A boolean check whose answer is reused for ``ttl`` seconds."""

    def __init__(
        self,
        probe: Callable[[], bool],
        ttl: float = REACHABILITY_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._probe = probe
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._checked_at: float | None = None
        self._value = False

    def __call__(self) -> bool:
        with self._lock:
            now = self._clock()
            if self._checked_at is None or now - self._checked_at >= self._ttl:
                self._value = bool(self._probe())
                self._checked_at = now
            return self._value


def resolve_target(
    settings: SettingsService,
    key_getter: Callable[[str], str | None] = secrets.get_key,
) -> tuple[str, str | None]:
    """(provider id, model or None for the provider default) for host proofreading."""
    choice = settings.host_proofread_provider_value()
    app_cloud = str(settings.proofreadCloudProvider)
    if choice == "auto" and not key_getter(OLLAMA_CLOUD_ID):
        # The app's own proofreading settings.
        if settings.proofread_target_value() == "cloud":
            return app_cloud, settings.proofread_model_value() or None
        return LOCAL_OLLAMA_ID, settings.proofread_local_model_value() or None
    if choice == "local":
        return LOCAL_OLLAMA_ID, settings.proofread_local_model_value() or None
    # ollama_cloud, or auto with an Ollama Cloud key. The model setting belongs to
    # the app's cloud provider, so it only applies when that is Ollama Cloud too.
    model = settings.proofread_model_value() if app_cloud == OLLAMA_CLOUD_ID else ""
    return OLLAMA_CLOUD_ID, model or None


class ProviderProofreader:
    """Builds the configured provider per request, so setting changes apply at once."""

    def __init__(
        self,
        settings: SettingsService,
        key_getter: Callable[[str], str | None] = secrets.get_key,
        provider_factory: Callable[[str, str, str | None], Any] | None = None,
        local_reachable: Callable[[], bool] | None = None,
    ) -> None:
        self._settings = settings
        self._key_getter = key_getter
        self._factory = provider_factory
        self._local_reachable = local_reachable or CachedProbe(ollama_reachable)

    def _target(self) -> tuple[str, str | None]:
        return resolve_target(self._settings, self._key_getter)

    @property
    def available(self) -> bool:
        """Usable right now: a key for cloud providers, a reachable local Ollama.

        May block for up to 1 s on the (cached) Ollama check: call it off the event loop.
        """
        provider_id, _model = self._target()
        cls = PROOFREAD_PROVIDERS.get(provider_id)
        if cls is None:
            return False
        if cls.requires_key:
            return bool(self._key_getter(provider_id))
        if provider_id == LOCAL_OLLAMA_ID:
            return self._local_reachable()
        return True

    def _build(self) -> Any:
        provider_id, model = self._target()
        cls = PROOFREAD_PROVIDERS.get(provider_id)
        if cls is None:
            raise ProofreadFailed("unknown provider")
        key = (self._key_getter(provider_id) or "") if cls.requires_key else ""
        if cls.requires_key and not key:
            raise ProofreadFailed("no api key")
        if self._factory is not None:
            return self._factory(provider_id, key, model)
        return cls(api_key=key, model=model)

    async def proofread(self, text: str, language: str, timeout: float) -> str:
        """Proofread ``text``; raises ProofreadTimeout / ProofreadFailed."""
        provider = self._build()
        provider.client.timeout = httpx.Timeout(timeout, connect=min(timeout, 3.0))

        def run() -> str:
            return str(provider.proofread(text, PROOFREAD_LEVEL, language).text)

        try:
            result = (await asyncio.wait_for(asyncio.to_thread(run), timeout)).strip()
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ProofreadTimeout from exc
        except Exception as exc:
            if isinstance(exc.__cause__, httpx.TimeoutException):
                raise ProofreadTimeout from exc
            log.info("proofread_failed error=%s", type(exc).__name__)
            raise ProofreadFailed(type(exc).__name__) from exc
        finally:
            # Closing also aborts a request that is still running after a timeout.
            threading.Thread(target=_close_quietly, args=(provider,), daemon=True).start()
        if not result:
            raise ProofreadFailed("empty response")
        return result


def _close_quietly(provider: Any) -> None:
    with contextlib.suppress(Exception):
        provider.close()
