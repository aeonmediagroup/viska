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
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from viska.core import secrets
from viska.core.keyring_guard import last_failure_reason
from viska.core.proofread import PROOFREAD_PROVIDERS, provider_options
from viska.core.proofread.ollama import DEFAULT_BASE_URL as LOCAL_OLLAMA_URL
from viska.core.settings import SettingsService
from viska.host.executors import IO, run

log = logging.getLogger("viska.host")

PROOFREAD_LEVEL = "intuitive"
OLLAMA_CLOUD_ID = "ollama-cloud"
LOCAL_OLLAMA_ID = "ollama"
REACHABILITY_TIMEOUT_S = 1.0
REACHABILITY_TTL_S = 30.0


MAX_PROOFREAD_DEADLINE_S = 120.0
CLIENT_CONNECT_TIMEOUT_S = 3.0


def proofread_deadline(chars: int) -> float:
    return min(MAX_PROOFREAD_DEADLINE_S, max(8.0, 8.0 + chars / 60.0))


class ProofreadTimeout(Exception):
    pass


class ProofreadFailed(Exception):
    pass


class Proofreader(Protocol):
    @property
    def available(self) -> bool: ...

    async def proofread(self, text: str, language: str, timeout: float,
                        system_override: str = "") -> str: ...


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
        key_getter: Callable[[str], str | None] = secrets.get_key_guarded,
        provider_factory: Callable[[str, str, str | None], Any] | None = None,
        local_reachable: Callable[[], bool] | None = None,
    ) -> None:
        self._settings = settings
        self._key_getter = key_getter
        self._factory = provider_factory
        self._local_reachable = local_reachable or CachedProbe(ollama_reachable)
        self._lock = threading.RLock()
        self._cached: Any = None
        self._cache_id: tuple[str, str | None, str, str] | None = None
        self._retry_at = 0.0

    def _key(self, account: str) -> str | None:
        if account == OLLAMA_CLOUD_ID and time.monotonic() < self._retry_at:
            return None
        value = self._key_getter(account)
        if account == OLLAMA_CLOUD_ID:
            self._retry_at = 0.0 if value else time.monotonic() + 300
        return value

    def _target(self) -> tuple[str, str | None]:
        return resolve_target(self._settings, self._key)

    @property
    def availability(self) -> tuple[bool, str | None]:
        provider_id, _model = self._target()
        cls = PROOFREAD_PROVIDERS.get(provider_id)
        if cls is None:
            return False, "disabled"
        if cls.requires_key and not self._key(provider_id):
            reason = (last_failure_reason(provider_id)
                      if self._key_getter is secrets.get_key_guarded else None)
            return False, reason or "no_api_key"
        if provider_id == LOCAL_OLLAMA_ID and not self._local_reachable():
            return False, "ollama_unreachable"
        return True, None

    @property
    def available(self) -> bool:
        return self.availability[0]

    def _build(self) -> Any:
        provider_id, model = self._target()
        cls = PROOFREAD_PROVIDERS.get(provider_id)
        if cls is None:
            raise ProofreadFailed("unknown provider")
        key = (self._key(provider_id) or "") if cls.requires_key else ""
        if cls.requires_key and not key:
            raise ProofreadFailed("no api key")
        if self._factory is not None:
            return self._factory(provider_id, key, model)
        return cls(
            api_key=key,
            model=model,
            **provider_options(provider_id, self._openrouter_provider()),
        )

    def _openrouter_provider(self) -> str:
        return str(self._settings.proofread_openrouter_provider_value())

    def _provider(self) -> Any:
        """The cached provider; rebuilt only when the target or key change.

        The per-call deadline is deliberately not part of the identity: it differs for
        nearly every text length, and rebuilding the provider means a new TCP+TLS
        connection per proofread. The deadline is enforced by the ``asyncio.wait_for``
        in :meth:`proofread` (plus the cancel check on each streamed chunk), so the
        shared client only carries a fixed ceiling. Concurrent proofreads share this
        client, so it must not be mutated per call; a per-request timeout would mean
        threading a parameter through every provider's ``_request``.
        """
        with self._lock:
            provider_id, model = self._target()
            cls = PROOFREAD_PROVIDERS.get(provider_id)
            key = self._key(provider_id) if cls is not None and cls.requires_key else ""
            fingerprint = hashlib.sha256((key or "").encode()).hexdigest()
            identity = (provider_id, model, fingerprint, self._openrouter_provider())
            if self._cached is None or identity != self._cache_id:
                _close_quietly(self._cached)
                self._cached = None
                provider = self._build()
                # Bound idle reads by the longest deadline a call can have.
                provider.client.timeout = httpx.Timeout(
                    MAX_PROOFREAD_DEADLINE_S, connect=CLIENT_CONNECT_TIMEOUT_S
                )
                self._cached = provider
                self._cache_id = identity
            return self._cached

    def _run(self, text: str, language: str, system_override: str,
             cancelled: threading.Event) -> str:
        # httpx.Client is thread-safe: concurrent proofreads share one provider.
        provider = self._provider()

        def check_cancelled(_chunk: str) -> None:
            if cancelled.is_set():
                raise ProofreadTimeout

        return str(provider.proofread(
            text, PROOFREAD_LEVEL, language, on_chunk=check_cancelled,
            system_override=system_override,
        ).text)

    async def proofread(self, text: str, language: str, timeout: float,
                        system_override: str = "") -> str:
        cancelled = threading.Event()
        try:
            result = (await asyncio.wait_for(
                run(IO, self._run, text, language, system_override, cancelled), timeout
            )).strip()
        except (TimeoutError, httpx.TimeoutException) as exc:
            cancelled.set()
            raise ProofreadTimeout from exc
        except Exception as exc:
            if isinstance(exc.__cause__, httpx.TimeoutException):
                raise ProofreadTimeout from exc
            log.info("proofread_failed error=%s", type(exc).__name__)
            raise ProofreadFailed(type(exc).__name__) from exc
        if not result:
            raise ProofreadFailed("empty response")
        return result

    def close(self) -> None:
        with self._lock:
            _close_quietly(self._cached)
            self._cached = None
            self._cache_id = None


def _close_quietly(provider: Any) -> None:
    if provider is not None:
        with contextlib.suppress(Exception):
            provider.close()
