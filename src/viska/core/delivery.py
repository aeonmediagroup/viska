"""One final-text pipeline for transcription, proofreading and delivery."""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import QObject, Signal, Slot

from viska.core.proofread.controller import ProofreadController
from viska.core.settings import SettingsService


class FinalizationPipeline(QObject):
    """Turns a raw transcript into exactly one effective final transcript.

    Automatic proofreading is deliberately owned here instead of by QML, so
    clipboard, output injection, history and notifications all consume the
    same text after the asynchronous operation has settled.
    """

    finalText = Signal(str)
    # Kept separate for consumers such as QML that only need the final text.
    # The opaque context travels with a recording through asynchronous
    # proofreading so output routing never uses a later recording's target.
    finalTextWithContext = Signal(str, object)
    statusChanged = Signal(str)

    def __init__(
        self,
        settings: SettingsService,
        proofread: ProofreadController,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._proofread = proofread
        self._pending: tuple[str, object | None] | None = None
        self._queued: list[tuple[str, object | None]] = []
        proofread.automaticReady.connect(self._on_automatic_ready)
        proofread.automaticFailed.connect(self._on_automatic_failed)
        proofread.busyChanged.connect(self._on_busy_changed)

    @Slot(str)
    def finalize(self, raw_text: str, context: object | None = None) -> None:
        if not raw_text:
            return
        self._queued.append((raw_text, context))
        self._start_next()

    def _start_next(self) -> None:
        if self._pending is not None or not self._queued or self._proofread.busy:
            return
        raw_text, context = self._queued.pop(0)
        mode = cast(str, self._settings.autoProofreadMode)
        if mode == "off":
            self._deliver(raw_text, context)
            self._start_next()
            return
        level = cast(str, self._settings.autoProofreadLevel)
        provider_id = (
            "ollama"
            if mode == "local"
            else cast(str, self._settings.proofreadCloudProvider)
        )
        if not self._proofread.request_automatic(raw_text, level, provider_id):
            self.statusChanged.emit(
                self.tr("Automatic proofreading was unavailable; delivered original text.")
            )
            self._deliver(raw_text, context)
            self._start_next()
            return
        self._pending = (raw_text, context)

    def _deliver(self, text: str, context: object | None) -> None:
        self.finalText.emit(text)
        self.finalTextWithContext.emit(text, context)

    def _on_automatic_ready(self, original: str, corrected: str) -> None:
        if self._pending is None or original != self._pending[0]:
            return
        _raw, context = self._pending
        self._pending = None
        self._deliver(corrected or original, context)
        self._start_next()

    def _on_automatic_failed(self, original: str, message: str, hint: str) -> None:
        if self._pending is None or original != self._pending[0]:
            return
        _raw, context = self._pending
        self._pending = None
        detail = message if not hint else f"{message} — {hint}"
        status = self.tr("Automatic proofreading failed; delivered original text.")
        self.statusChanged.emit(status + " " + detail)
        self._deliver(original, context)
        self._start_next()

    def _on_busy_changed(self, busy: bool) -> None:
        if not busy:
            self._start_next()
