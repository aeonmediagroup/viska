"""QML-facing proofread orchestration: worker thread, streaming, usage."""

from __future__ import annotations

import contextlib
import threading
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core import secrets
from viska.core.proofread import PROOFREAD_PROVIDERS
from viska.core.proofread.diffview import diff_html
from viska.core.settings import SettingsService


class ProofreadController(QObject):
    previewChunk = Signal(str)  # accumulated streaming text (S4-5)
    previewReady = Signal(str, str, str)  # original, corrected, diff html
    failed = Signal(str, str)  # message, hint
    busyChanged = Signal(bool)

    _workDone = Signal(str, str, str, str)  # original, corrected, error, hint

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
        self._factory = provider_factory or self._build_provider
        self._busy = False
        self._workDone.connect(self._on_work_done)

    def _get_busy(self) -> bool:
        return self._busy

    busy = Property(bool, _get_busy, notify=busyChanged)

    def _set_busy(self, value: bool) -> None:
        if value != self._busy:
            self._busy = value
            self.busyChanged.emit(value)

    def _build_provider(self, provider_id: str) -> Any:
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
        # Local (Ollama) and cloud models are separate settings — one shared
        # field meant a cloud model name silently broke the local button.
        if provider_id == "ollama":
            model = self._settings.proofread_local_model_value() or None
        else:
            model = self._settings.proofread_model_value() or None
        return cls(api_key=key, model=model)

    def _prompt_language(self) -> str:
        hint = self._settings.proofread_prompt_language()
        return hint if hint in ("en", "sv") else self._ui_language

    @Slot(str, str)
    @Slot(str, str, str)
    def request(self, text: str, level: str, provider_id: str = "ollama") -> None:
        """provider_id: "ollama" for the privacy button, a cloud id otherwise."""
        if self._busy or not text.strip():
            return
        try:
            provider = self._factory(provider_id)
        except PermissionError as exc:
            self.failed.emit(str(exc), self.tr("Add one under Cloud providers."))
            return
        except Exception as exc:
            self.failed.emit(str(exc), "")
            return
        self._set_busy(True)
        prompt_language = self._prompt_language()
        custom_prompt = self._settings.proofread_custom_prompt_value()

        def run() -> None:
            try:
                result = provider.proofread(
                    text, level, prompt_language,
                    on_chunk=self.previewChunk.emit,
                    system_override=custom_prompt,
                )
                self._record_usage(provider_id, provider, result)
                self._workDone.emit(text, result.text, "", "")
            except Exception as exc:
                self._workDone.emit(text, "", str(exc), getattr(exc, "hint", ""))
            finally:
                provider.close()

        threading.Thread(target=run, name="viska-proofread", daemon=True).start()

    @Slot(str, result=str)
    def promptPreview(self, level: str) -> str:
        """The bundled prompt for a level — shown in the Settings editor."""
        from viska.core.proofread.base import load_prompt

        try:
            return load_prompt(level, self._prompt_language())
        except Exception:
            return ""

    def _record_usage(self, provider_id: str, provider: Any, result: Any) -> None:
        if self._tracker is None or not self._settings.usage_tracking_enabled_value():
            return
        with contextlib.suppress(Exception):  # stats must never break proofreading
            self._tracker.record(
                provider_id, f"proofread:{provider.model}",
                tokens_in=result.tokens_in, tokens_out=result.tokens_out,
                cost_uusd=result.cost_uusd,
            )

    def _on_work_done(self, original: str, corrected: str, error: str, hint: str) -> None:
        self._set_busy(False)
        if error:
            self.failed.emit(error, hint)
            return
        self.previewReady.emit(original, corrected, diff_html(original, corrected))
