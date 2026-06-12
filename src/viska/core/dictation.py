"""The dictation pipeline: recorder → VAD/auto-stop → engine → text signals.

Owns the whole flow behind the record button, tray, CLI and D-Bus verbs.
Transcription runs on a worker thread; results come back to the GUI
thread through the _workDone signal. The engine stays loaded between
utterances and reloads only when the model or thread count changes.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, cast

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtGui import QGuiApplication

from viska.core.models.catalog import CatalogModel, load_catalog
from viska.core.models.registry import model_path, models_dir, select_model
from viska.core.settings import SettingsService
from viska.core.sounds import CuePlayer
from viska.core.state import AppController, AppState

MIN_UTTERANCE_SECONDS = 0.3

Notifier = Callable[[str, str], None]


class DictationService(QObject):
    partialText = Signal(str)  # accumulated transcript of the utterance in flight
    finalText = Signal(str)
    levelChanged = Signal(float)
    errorOccurred = Signal(str, str)  # message, fix hint
    modelStatusChanged = Signal()

    _workDone = Signal(str, str, str)  # text, error, hint (worker → GUI thread)

    def __init__(
        self,
        controller: AppController,
        settings: SettingsService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._settings = settings
        self._cues = CuePlayer(self)
        self._recorder: Any = None
        self._engine: Any = None
        self._engine_key: tuple[str, int] | None = None
        self._vad: Any = None
        self._frames: Any = None
        self._autostop: Any = None
        self._worker: threading.Thread | None = None
        self._level = 0.0
        self.notifier: Notifier | None = None
        self._workDone.connect(self._on_work_done)
        settings.modelIdChanged.connect(lambda _: self.modelStatusChanged.emit())

    def _set_level(self, level: float) -> None:
        self._level = level
        self.levelChanged.emit(level)

    def _get_level(self) -> float:
        return self._level

    level = Property(float, _get_level, notify=levelChanged)

    # -- model status ----------------------------------------------------

    def current_model(self) -> CatalogModel | None:
        directory = models_dir(self._settings.models_dir_value())
        return select_model(
            load_catalog(),
            directory,
            preferred_id=cast(str, self._settings.modelId),
            language_hint=cast(str, self._settings.languageHint),
        )

    def _get_model_name(self) -> str:
        model = self.current_model()
        return model.name if model is not None else ""

    modelName = Property(str, _get_model_name, notify=modelStatusChanged)

    @Slot()
    def refreshModelStatus(self) -> None:
        self.modelStatusChanged.emit()

    # -- recording -------------------------------------------------------

    @Slot()
    def toggle(self) -> None:
        if self._controller.app_state is AppState.LISTENING:
            self.stopListening()
        else:
            self.startListening()

    @Slot()
    def startListening(self) -> None:
        if self._controller.app_state in (AppState.LISTENING, AppState.TRANSCRIBING):
            return
        model = self.current_model()
        if model is None:
            self._controller.fail()
            self.errorOccurred.emit(
                self.tr("No speech model installed"),
                self.tr("Run the setup guide or download a model first."),
            )
            return
        try:
            if self._recorder is None:
                from viska.core.audio import AudioRecorder

                self._recorder = AudioRecorder(self)
                self._recorder.levelChanged.connect(self._set_level)
                self._recorder.frameCaptured.connect(self._on_frame)
                self._recorder.errorOccurred.connect(self._on_recorder_error)
        except Exception as exc:
            self._controller.fail()
            self.errorOccurred.emit(
                str(exc), self.tr('Install the audio extra: pip install "viska[stt]"')
            )
            return
        self._setup_vad()
        if not self._recorder.start(cast(str, self._settings.audioDevice)):
            self._controller.fail()
            return
        self._controller.startListening()
        if self._settings.soundCues:
            self._cues.play("start")

    def _setup_vad(self) -> None:
        self._vad = None
        self._frames = None
        self._autostop = None
        silence = cast(float, self._settings.silenceAutostopSeconds)
        if not self._settings.vadEnabled or silence <= 0:
            return
        try:
            from viska.core.vad import FrameBuffer, SilenceAutoStop, create_vad

            self._vad = create_vad()
            self._frames = FrameBuffer()
            self._autostop = SilenceAutoStop(silence)
        except Exception:
            pass  # VAD is an optimisation; dictation works without it

    def _on_frame(self, block: Any) -> None:
        if self._vad is None or self._autostop is None:
            return
        for frame in self._frames.push(block):
            if self._autostop.feed(self._vad.prob(frame)):
                self.stopListening()
                return

    def _on_recorder_error(self, message: str) -> None:
        self._controller.fail()
        self.errorOccurred.emit(message, "")
        if self._settings.soundCues:
            self._cues.play("error")

    @Slot()
    def stopListening(self) -> None:
        if self._controller.app_state is not AppState.LISTENING:
            return
        utterance = self._recorder.stop()
        if utterance.size < MIN_UTTERANCE_SECONDS * 16_000:
            self._controller.reset()  # too short to mean anything
            return
        model = self.current_model()
        if model is None:
            self._controller.reset()
            return
        self._controller.startTranscribing()
        self._worker = threading.Thread(
            target=self._transcribe, args=(utterance, model), daemon=True
        )
        self._worker.start()

    # -- transcription (worker thread) ------------------------------------

    def _ensure_engine(self, model: CatalogModel) -> Any:
        threads = self._settings.stt_threads_value()
        key = (model.id, threads)
        if self._engine is not None and self._engine_key == key:
            return self._engine
        if self._engine is not None:
            self._engine.unload()
            self._engine = None
        from viska.core.engines.whispercpp import WhisperCppEngine

        directory = models_dir(self._settings.models_dir_value())
        engine = WhisperCppEngine(model_path(model, directory), threads=threads)
        engine.load()
        self._engine = engine
        self._engine_key = key
        return engine

    def _transcribe(self, audio: Any, model: CatalogModel) -> None:
        try:
            engine = self._ensure_engine(model)
            parts: list[str] = []

            def on_segment(segment: Any) -> None:
                parts.append(segment.text)
                from viska.core.engines.base import strip_non_speech

                self.partialText.emit(strip_non_speech(" ".join(parts)))

            language = cast(str, self._settings.languageHint)
            result = engine.transcribe(audio, language=language, on_segment=on_segment)
            self._workDone.emit(result.text, "", "")
        except Exception as exc:
            hint = getattr(exc, "hint", "")
            self._workDone.emit("", str(exc), hint)

    # -- back on the GUI thread -------------------------------------------

    def _on_work_done(self, text: str, error: str, hint: str) -> None:
        if error:
            self._controller.fail()
            self.errorOccurred.emit(error, hint)
            if self._settings.soundCues:
                self._cues.play("error")
            return
        self._controller.reset()
        if self._settings.soundCues:
            self._cues.play("stop")
        if text:
            self.finalText.emit(text)
            if self._settings.autoCopy:
                clipboard = QGuiApplication.clipboard()
                if clipboard is not None:
                    clipboard.setText(text)
            if self._settings.notificationsEnabled and self.notifier is not None:
                preview = text if len(text) <= 80 else text[:77] + "…"
                self.notifier(self.tr("Transcription ready"), preview)

    def shutdown(self) -> None:
        if self._recorder is not None and self._recorder.is_recording:
            self._recorder.stop()
        if self._engine is not None:
            self._engine.unload()
            self._engine = None
