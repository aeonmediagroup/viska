"""QML-facing proofread orchestration: worker thread, streaming, usage."""

from __future__ import annotations

import contextlib
import logging
import threading
from dataclasses import dataclass
from typing import Any, cast

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core import secrets
from viska.core.proofread import PROOFREAD_PROVIDERS
from viska.core.proofread.diffview import diff_html
from viska.core.settings import SettingsService

log = logging.getLogger("viska.proofread")


@dataclass(frozen=True)
class AutomaticProofreadConfig:
    """Settings captured when an automatic proofreading job is queued."""

    mode: str
    level: str
    provider_id: str
    model: str
    prompt_language: str
    custom_prompt: str


class ProofreadController(QObject):
    previewChunk = Signal(str)  # accumulated streaming text (S4-5)
    previewReady = Signal(str, str, str)  # original, corrected, diff html
    failed = Signal(str, str)  # message, hint
    automaticReady = Signal(str, str)  # original, corrected; no preview dialog
    automaticFailed = Signal(str, str, str)  # original, message, hint
    busyChanged = Signal(bool)

    _workDone = Signal(str, str, str, str, bool)  # original, corrected, error, hint, automatic

    def __init__(
        self,
        settings: SettingsService,
        tracker: Any = None,
        ui_language: str = "en",
        provider_factory: Any = None,  # tests inject a fake
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._tracker = tracker
        self._ui_language = ui_language
        self._factory = provider_factory
        self._busy = False
        self._closed = False
        self._workDone.connect(self._on_work_done)

    def _get_busy(self) -> bool:
        return self._busy

    busy = Property(bool, _get_busy, notify=busyChanged)

    def _set_busy(self, value: bool) -> None:
        if value != self._busy:
            self._busy = value
            self.busyChanged.emit(value)

    def _build_provider(self, provider_id: str, model: str | None = None) -> Any:
        cls = PROOFREAD_PROVIDERS.get(provider_id)
        if cls is None:
            raise ValueError(f"unknown proofread provider: {provider_id}")
        key = ""
        if cls.requires_key:
            key = secrets.get_key(provider_id) or ""
            if not key:
                raise PermissionError(
                    f"no API key stored for {cls.name}"
                )
        if model is None:
            # Local (Ollama) and cloud models are separate settings — one shared
            # field meant a cloud model name silently broke the local button.
            if provider_id == "ollama":
                model = self._settings.proofread_local_model_value()
            else:
                model = self._settings.proofread_model_value()
        return cls(api_key=key, model=model or None)

    def _prompt_language(self) -> str:
        hint = self._settings.proofread_prompt_language()
        return hint if hint in ("en", "sv") else self._ui_language

    def automatic_config(self) -> AutomaticProofreadConfig:
        """Capture automatic-proofreading settings before delivery queues work."""
        mode = cast(str, self._settings.autoProofreadMode)
        provider_id = (
            "ollama"
            if mode == "local"
            else cast(str, self._settings.proofreadCloudProvider)
        )
        model = (
            self._settings.proofread_local_model_value()
            if provider_id == "ollama"
            else self._settings.proofread_model_value()
        )
        return AutomaticProofreadConfig(
            mode=mode,
            level=cast(str, self._settings.autoProofreadLevel),
            provider_id=provider_id,
            model=model,
            prompt_language=self._prompt_language(),
            custom_prompt=self._settings.proofread_custom_prompt_value(),
        )

    @Slot(str, str)
    @Slot(str, str, str)
    def request(self, text: str, level: str, provider_id: str = "ollama") -> None:
        """provider_id: "ollama" for the privacy button, a cloud id otherwise."""
        self._start_request(text, level, provider_id, automatic=False)

    def request_automatic(
        self,
        text: str,
        level: str,
        provider_id: str = "ollama",
        *,
        config: AutomaticProofreadConfig | None = None,
    ) -> bool:
        """Start explicitly configured automatic proofreading without a preview/diff."""
        return self._start_request(text, level, provider_id, automatic=True, config=config)

    def _start_request(
        self,
        text: str,
        level: str,
        provider_id: str,
        automatic: bool,
        config: AutomaticProofreadConfig | None = None,
    ) -> bool:
        if self._closed or self._busy or not text.strip():
            return False
        config = config or self._request_config(level, provider_id)
        try:
            provider = (
                self._factory(config.provider_id)
                if self._factory is not None
                else self._build_provider(config.provider_id, config.model)
            )
        except PermissionError as exc:
            hint = self.tr("Add one under Cloud providers.")
            if automatic:
                self.automaticFailed.emit(text, str(exc), hint)
            else:
                self.failed.emit(str(exc), hint)
            return False
        except Exception as exc:
            if automatic:
                self.automaticFailed.emit(text, str(exc), "")
            else:
                self.failed.emit(str(exc), "")
            return False
        self._set_busy(True)

        def run() -> None:
            corrected = ""
            error = ""
            hint = ""
            try:
                result = provider.proofread(
                    text, config.level, config.prompt_language,
                    on_chunk=self._emit_preview_chunk,
                    system_override=config.custom_prompt,
                )
                corrected = result.text
                self._record_usage(config.provider_id, provider, result)
            except Exception as exc:
                # Do not log the transcript or provider error body: either may contain
                # dictated text. The event metadata remains useful in viska.log.
                log.warning(
                    "Proofreading failed (provider=%s, level=%s, automatic=%s, error=%s)",
                    config.provider_id,
                    config.level,
                    automatic,
                    type(exc).__name__,
                )
                error = str(exc)
                hint = getattr(exc, "hint", "")
            finally:
                with contextlib.suppress(Exception):
                    provider.close()
            if not self._closed:
                self._workDone.emit(text, corrected, error, hint, automatic)

        threading.Thread(target=run, name="viska-proofread", daemon=True).start()
        return True

    def _request_config(self, level: str, provider_id: str) -> AutomaticProofreadConfig:
        model = (
            self._settings.proofread_local_model_value()
            if provider_id == "ollama"
            else self._settings.proofread_model_value()
        )
        return AutomaticProofreadConfig(
            mode="manual",
            level=level,
            provider_id=provider_id,
            model=model,
            prompt_language=self._prompt_language(),
            custom_prompt=self._settings.proofread_custom_prompt_value(),
        )

    def _emit_preview_chunk(self, text: str) -> None:
        if not self._closed:
            self.previewChunk.emit(text)

    @Slot(str, result=str)
    def promptPreview(self, level: str) -> str:
        """The bundled prompt for a level — shown in the Settings editor."""
        from viska.core.proofread.base import load_prompt

        try:
            return load_prompt(level, self._prompt_language())
        except Exception:
            return ""

    def _record_usage(self, provider_id: str, provider: Any, result: Any) -> None:
        if (
            self._closed
            or self._tracker is None
            or not self._settings.usage_tracking_enabled_value()
        ):
            return
        with contextlib.suppress(Exception):  # stats must never break proofreading
            self._tracker.record(
                provider_id, f"proofread:{provider.model}",
                tokens_in=result.tokens_in, tokens_out=result.tokens_out,
                cost_uusd=result.cost_uusd,
            )

    def _on_work_done(
        self, original: str, corrected: str, error: str, hint: str, automatic: bool
    ) -> None:
        if self._closed:
            return
        self._set_busy(False)
        if error:
            if automatic:
                self.automaticFailed.emit(original, error, hint)
            else:
                self.failed.emit(error, hint)
            return
        if automatic:
            self.automaticReady.emit(original, corrected)
        else:
            self.previewReady.emit(original, corrected, diff_html(original, corrected))

    def shutdown(self) -> None:
        """Stop publishing worker activity without waiting for an in-flight request."""
        if self._closed:
            return
        self._closed = True
        self._set_busy(False)
