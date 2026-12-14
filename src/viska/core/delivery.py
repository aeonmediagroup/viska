"""One final-text pipeline for transcription, proofreading and delivery."""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace

from PySide6.QtCore import Property, QObject, QProcess, QTimer, Signal, Slot

from viska.core.appmodes import disables_proofreading, match_app_mode, style_prompt
from viska.core.inject.router import DeliveryContext
from viska.core.proofread.base import ProofreadError, command_prompt
from viska.core.proofread.controller import AutomaticProofreadConfig, ProofreadController
from viska.core.settings import SettingsService
from viska.core.textrules import apply_replacements, apply_spoken_punctuation, split_submit_word
from viska.core.translate import translation_prompt

_ACTIVE_PROCESSES: set[QProcess] = set()


@dataclass(frozen=True)
class _FinalizationRequest:
    raw_text: str
    context: object | None
    config: AutomaticProofreadConfig
    command: str = ""
    translate: bool = False
    submit: bool = False
    rewrite: bool = False


@dataclass(frozen=True)
class _Outcome:
    """What proofreading did to one result (nothing, unless it ran and succeeded)."""

    proofread: bool = False
    # The text handed to the proofreader (after spoken punctuation and replacements,
    # before the model), kept only when the model changed it.
    original: str = ""


_NO_PROOFREAD = _Outcome()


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
    # Final text together with the text as it was before proofreading ("" when
    # proofreading did not change it). History records this one.
    finalTextWithOriginal = Signal(str, str)
    statusChanged = Signal(str)
    lastRawTextChanged = Signal()
    lastWasProofreadChanged = Signal()
    lastFinalTextChanged = Signal()
    # restoreOriginal() asks the app shell to show and copy this text.
    originalRestoreRequested = Signal(str)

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
        self.command_timeout_ms = 5000
        self._commands: dict[
            QProcess, tuple[str, object | None, QTimer, bool, int, _Outcome]
        ] = {}
        self._last_raw = ""
        self._last_proofread = False
        self._last_final = ""
        # Results leave in the order their jobs finished proofreading, however long a
        # post-processing command takes: a finished result waits for every earlier one.
        self._next_sequence = 0
        self._next_release = 0
        self._ready: dict[int, tuple[str, object | None, bool, _Outcome]] = {}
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
        translate: bool = False,
        language: str = "",
    ) -> None:
        """proofread is a per-recording override of the automatic switch
        (None follows the setting; True/False force it on/off).

        language is the recording's dictation language (frozen when it started, or
        the one the engine reported under automatic detection). It alone decides
        spoken punctuation and the send word, never the proofreading prompt's
        language; "" means unknown, and then neither applies."""
        if self._closed:
            return
        selection = context.command_selection if isinstance(context, DeliveryContext) else ""
        rewrite = bool(selection)
        if rewrite and not raw_text.strip():
            self.statusChanged.emit(self.tr("Rewrite failed; nothing was changed."))
            return
        if not raw_text:
            return
        config = self._proofread.automatic_config(
            override=True if rewrite else False if skip_local_proofread else
            True if translate else proofread
        )
        if rewrite:
            if config.mode == "off":
                self.statusChanged.emit(self.tr(
                    "Rewrite needs a proofreading model. Choose one under Proofreading."
                ))
                return
            try:
                config = replace(
                    config, level="intuitive",
                    custom_prompt=command_prompt(raw_text.strip(), config.prompt_language),
                )
            except ProofreadError:
                self.statusChanged.emit(self.tr("Rewrite failed; nothing was changed."))
                return
            self._queued.append(_FinalizationRequest(
                selection, context, config, rewrite=True
            ))
            self._start_next()
            return
        if translate and not skip_local_proofread:
            config = replace(
                config, level="intuitive",
                custom_prompt=translation_prompt(self._settings.translate_to_value()),
            )
        if not translate and not skip_local_proofread and isinstance(context, DeliveryContext):
            mode = match_app_mode(self._settings.app_modes_value(), context.app_id)
            if mode is not None:
                if disables_proofreading(mode):
                    config = replace(config, mode="off")
                else:
                    prompt = style_prompt(mode, config.level, config.custom_prompt,
                                          config.prompt_language)
                    if prompt is not None:
                        config = replace(config, custom_prompt=prompt)
        text = raw_text
        if self._settings.spoken_punctuation_value():
            text = apply_spoken_punctuation(text, language)
        text = apply_replacements(text, self._settings.replacements_value())
        text, submit = (
            split_submit_word(text, language)
            if self._settings.voice_submit_value() else (text, False)
        )
        self._queued.append(_FinalizationRequest(
            text, context, config, self._settings.post_command_value(), translate, submit
        ))
        self._start_next()

    def _start_next(self) -> None:
        if self._closed or self._pending is not None or not self._queued or self._proofread.busy:
            return
        request = self._queued.pop(0)
        if request.config.mode == "off" and request.rewrite:
            self.statusChanged.emit(self.tr(
                "Rewrite needs a proofreading model. Choose one under Proofreading."
            ))
            self._start_next()
            return
        if request.config.mode == "off":
            self._finish(request.raw_text, request)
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
                self.tr("Rewrite failed; nothing was changed.")
                if request.rewrite else
                self.tr("Translation was unavailable; delivered the original text.")
                if request.translate else
                self.tr("Automatic proofreading was unavailable; delivered original text.")
            )
            if not request.rewrite:
                self._finish(request.raw_text, request)
            self._start_next()

    def _finish(
        self, text: str, request: _FinalizationRequest, outcome: _Outcome = _NO_PROOFREAD
    ) -> None:
        sequence = self._next_sequence
        self._next_sequence += 1
        if not request.command or self._closed:
            self._release_in_order(sequence, text, request.context, request.submit, outcome)
            return
        process = QProcess(self)
        _ACTIVE_PROCESSES.add(process)
        timer = QTimer(process)
        timer.setSingleShot(True)
        self._commands[process] = (
            text, request.context, timer, request.submit, sequence, outcome
        )

        def complete(success: bool) -> None:
            # Popping the entry is what makes this run exactly once per command, however
            # it ends (output, failure, start error, timeout or shutdown): the place in
            # the delivery order is released here and nowhere else.
            original = self._commands.pop(process, None)
            if original is None:
                return
            source, context, clock, submit, sequence, result = original
            clock.stop()
            output = bytes(process.readAllStandardOutput().data()).decode("utf-8", errors="replace")
            if not success or not output.strip():
                self.statusChanged.emit(self.tr(
                    "The post-processing command failed; delivered the text unchanged."
                ))
                output = source
            else:
                output = output.rstrip("\r\n")
            self._release_in_order(sequence, output, context, submit, result)
            if process.state() == QProcess.ProcessState.NotRunning:
                _ACTIVE_PROCESSES.discard(process)

        def finished(code: int, status: QProcess.ExitStatus) -> None:
            complete(code == 0 and status == QProcess.ExitStatus.NormalExit)
            _ACTIVE_PROCESSES.discard(process)

        process.finished.connect(finished)
        process.errorOccurred.connect(lambda _error: complete(False))

        def timeout() -> None:
            complete(False)
            process.kill()

        timer.timeout.connect(timeout)
        process.setProgram("cmd" if sys.platform == "win32" else "sh")
        process.setArguments(["/c" if sys.platform == "win32" else "-c", request.command])
        process.start()
        timer.start(self.command_timeout_ms)
        process.write(text.encode("utf-8"))
        process.closeWriteChannel()

    def _release_in_order(
        self, sequence: int, text: str, context: object | None, submit: bool,
        outcome: _Outcome = _NO_PROOFREAD,
    ) -> None:
        self._ready[sequence] = (text, context, submit, outcome)
        while self._next_release in self._ready:
            ready = self._ready.pop(self._next_release)
            self._next_release += 1  # before delivering: a slot may re-enter this class
            self._deliver(*ready)

    def _deliver(
        self, text: str, context: object | None, submit: bool = False,
        outcome: _Outcome = _NO_PROOFREAD,
    ) -> None:
        if submit and isinstance(context, DeliveryContext):
            context = replace(context, submit=True)
        # Settle the latest-result state first, so every consumer of the signals
        # below reads the properties of the dictation it was just told about.
        self._set_last(text, outcome)
        self.finalText.emit(text)
        self.finalTextWithOriginal.emit(text, outcome.original)
        self.finalTextWithContext.emit(text, context)

    def _set_last(self, text: str, outcome: _Outcome) -> None:
        if text != self._last_final:
            self._last_final = text
            self.lastFinalTextChanged.emit()
        if outcome.original != self._last_raw:
            self._last_raw = outcome.original
            self.lastRawTextChanged.emit()
        if outcome.proofread != self._last_proofread:
            self._last_proofread = outcome.proofread
            self.lastWasProofreadChanged.emit()

    @Slot(result=bool)
    def restoreOriginal(self) -> bool:
        """Ask the app shell to put the latest dictation's pre-proofreading text in the
        editor and on the clipboard. Never types into another application."""
        if not self._last_raw:
            return False
        self.originalRestoreRequested.emit(self._last_raw)
        return True

    def _get_last_raw_text(self) -> str:
        return self._last_raw

    def _get_last_was_proofread(self) -> bool:
        return self._last_proofread

    def _get_last_final_text(self) -> str:
        return self._last_final

    lastRawText = Property(str, _get_last_raw_text, notify=lastRawTextChanged)
    lastWasProofread = Property(bool, _get_last_was_proofread, notify=lastWasProofreadChanged)
    lastFinalText = Property(str, _get_last_final_text, notify=lastFinalTextChanged)

    def _on_automatic_ready(self, original: str, corrected: str) -> None:
        if self._closed or self._pending is None or original != self._pending.raw_text:
            return
        request = self._pending
        self._pending = None
        if request.rewrite:
            if corrected and corrected.strip():
                self._finish(corrected, request)
            else:
                self.statusChanged.emit(self.tr("Rewrite failed; nothing was changed."))
            self._start_next()
            return
        text = corrected or original
        # A model may "correct" a replaced term back; apply the user's spelling again.
        text = apply_replacements(text, self._settings.replacements_value())
        self._finish(text, request, _Outcome(
            proofread=True, original=request.raw_text if text != request.raw_text else ""
        ))
        self._start_next()

    def _on_automatic_failed(self, original: str, message: str, hint: str) -> None:
        if self._closed or self._pending is None or original != self._pending.raw_text:
            return
        request = self._pending
        self._pending = None
        detail = message if not hint else f"{message} — {hint}"
        status = (self.tr("Rewrite failed; nothing was changed.")
                  if request.rewrite else
                  self.tr("Translation failed; delivered the original text.")
                  if request.translate else
                  self.tr("Automatic proofreading failed; delivered original text."))
        self.statusChanged.emit(status + " " + detail)
        if not request.rewrite:
            self._finish(original, request)
        self._start_next()

    def _on_busy_changed(self, busy: bool) -> None:
        if not self._closed and not busy:
            self._start_next()

    def shutdown(self) -> None:
        """Deliver raw text before closing while an in-flight worker unwinds."""
        if self._closed:
            return
        self._closed = True
        for process, (text, context, timer, submit, sequence, outcome) in list(
            self._commands.items()
        ):
            timer.stop()
            process.kill()
            self._release_in_order(sequence, text, context, submit, outcome)
        self._commands.clear()
        requests = ([self._pending] if self._pending is not None else []) + self._queued
        self._pending = None
        self._queued = []
        for request in requests:
            if request.rewrite:
                self.statusChanged.emit(self.tr("Rewrite failed; nothing was changed."))
                continue
            self.statusChanged.emit(
                self.tr("Translation failed; delivered the original text.")
                if request.translate else
                self.tr("Automatic proofreading failed; delivered original text.")
            )
            self._deliver(request.raw_text, request.context, request.submit)
