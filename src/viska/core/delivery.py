"""One final-text pipeline for transcription, proofreading and delivery."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal, Slot

from viska.core.proofread.controller import AutomaticProofreadConfig, ProofreadController
from viska.core.settings import SettingsService


@dataclass(frozen=True)
class _FinalizationRequest:
    raw_text: str
    context: object | None
    config: AutomaticProofreadConfig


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
        self._pending: _FinalizationRequest | None = None
        self._queued: list[_FinalizationRequest] = []
        self._closed = False
        proofread.automaticReady.connect(self._on_automatic_ready)
        proofread.automaticFailed.connect(self._on_automatic_failed)
        proofread.busyChanged.connect(self._on_busy_changed)

    @Slot(str)
    def finalize(
        self,
        raw_text: str,
        context: object | None = None,
        proofread: bool | None = None,
        skip_local_proofread: bool = False,
    ) -> None:
        """proofread is a per-recording override of the automatic switch
        (None follows the setting; True/False force it on/off)."""
        if self._closed or not raw_text:
            return
        self._queued.append(
            _FinalizationRequest(
                raw_text, context, self._proofread.automatic_config(
                    override=False if skip_local_proofread else proofread
                )
            )
        )
        self._start_next()

    def _start_next(self) -> None:
        if self._closed or self._pending is not None or not self._queued or self._proofread.busy:
            return
        request = self._queued.pop(0)
        if request.config.mode == "off":
            self._deliver(request.raw_text, request.context)
            self._start_next()
            return
        # Set this before calling into the controller: a factory can fail or a
        # fake can complete synchronously, and both emit automatic signals.
        self._pending = request
        if not self._proofread.request_automatic(
            request.raw_text,
            request.config.level,
            request.config.provider_id,
            config=request.config,
        ) and self._pending is request:
            self._pending = None
            self.statusChanged.emit(
                self.tr("Automatic proofreading was unavailable; delivered original text.")
            )
            self._deliver(request.raw_text, request.context)
            self._start_next()

    def _deliver(self, text: str, context: object | None) -> None:
        self.finalText.emit(text)
        self.finalTextWithContext.emit(text, context)

    def _on_automatic_ready(self, original: str, corrected: str) -> None:
        if self._closed or self._pending is None or original != self._pending.raw_text:
            return
        context = self._pending.context
        self._pending = None
        self._deliver(corrected or original, context)
        self._start_next()

    def _on_automatic_failed(self, original: str, message: str, hint: str) -> None:
        if self._closed or self._pending is None or original != self._pending.raw_text:
            return
        context = self._pending.context
        self._pending = None
        detail = message if not hint else f"{message} — {hint}"
        status = self.tr("Automatic proofreading failed; delivered original text.")
        self.statusChanged.emit(status + " " + detail)
        self._deliver(original, context)
        self._start_next()

    def _on_busy_changed(self, busy: bool) -> None:
        if not self._closed and not busy:
            self._start_next()

    def shutdown(self) -> None:
        """Deliver raw text before closing while an in-flight worker unwinds."""
        if self._closed:
            return
        self._closed = True
        requests = ([self._pending] if self._pending is not None else []) + self._queued
        self._pending = None
        self._queued = []
        for request in requests:
            self.statusChanged.emit(
                self.tr("Automatic proofreading failed; delivered original text.")
            )
            self._deliver(request.raw_text, request.context)
