"""Async proofreading for host requests, on the core provider classes.

The Qt-bound ProofreadController is not used. Provider, model and API key come
from the host's own proofreading settings and keyring: target ``cloud`` uses
the configured cloud provider (Ollama Cloud by default), target ``local`` the
local Ollama. Only exception types are logged, never text or response bodies.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from viska.core import secrets
from viska.core.proofread import PROOFREAD_PROVIDERS
from viska.core.settings import SettingsService

log = logging.getLogger("viska.host")

PROOFREAD_LEVEL = "intuitive"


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


class ProviderProofreader:
    """Builds the configured provider per request, so setting changes apply at once."""

    def __init__(
        self,
        settings: SettingsService,
        key_getter: Callable[[str], str | None] = secrets.get_key,
        provider_factory: Callable[[str, str, str | None], Any] | None = None,
    ) -> None:
        self._settings = settings
        self._key_getter = key_getter
        self._factory = provider_factory

    def _target(self) -> tuple[str, str | None]:
        """(provider id, model or None for the provider default)."""
        if self._settings.proofread_target_value() == "cloud":
            provider_id = str(self._settings.proofreadCloudProvider)
            return provider_id, self._settings.proofread_model_value() or None
        return "ollama", self._settings.proofread_local_model_value() or None

    @property
    def available(self) -> bool:
        provider_id, _model = self._target()
        cls = PROOFREAD_PROVIDERS.get(provider_id)
        if cls is None:
            return False
        return not cls.requires_key or bool(self._key_getter(provider_id))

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
