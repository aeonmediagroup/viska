"""The dictation pipeline: recorder → VAD/auto-stop → engine → text signals.

Owns the whole flow behind the record button, tray, CLI and D-Bus verbs.
Transcription runs on a worker thread; results come back to the GUI
thread through the _workDone signal. The engine stays loaded between
utterances and reloads only when the model or thread count changes.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, cast

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from viska.core.audio import TARGET_RATE
from viska.core.engines.base import (
    Segment,
    SegmentCallback,
    TranscribeResult,
    drop_edge_hallucinations,
    strip_non_speech,
)
from viska.core.filechooser import NativeAudioFileChooser
from viska.core.models.catalog import CatalogModel, load_catalog
from viska.core.models.registry import is_installed, model_path, models_dir, select_model
from viska.core.settings import SettingsService
from viska.core.sounds import CuePlayer
from viska.core.startup import no_console_subprocess_kwargs as _no_console_subprocess_kwargs
from viska.core.state import AppController, AppState

MIN_UTTERANCE_SECONDS = 0.3
LONG_FORM_THRESHOLD_SECONDS = 120
LONG_FORM_CHUNK_SECONDS = 60
# Chunk boundaries are placed in the quietest window of the last part of each
# chunk. Cutting inside a pause, without overlap, avoids the duplicated or
# half-heard words that fixed-length overlapping chunks produced at seams.
LONG_FORM_CUT_SEARCH_SECONDS = 15
LONG_FORM_CUT_WINDOW_MS = 300
LONG_FORM_CUT_HOP_MS = 20
LONG_FORM_MIN_TAIL_SECONDS = 10
PREVIEW_EMIT_INTERVAL_SECONDS = 0.25
FFMPEG_EXPORT_TIMEOUT_SECONDS = 60
FFMPEG_DECODE_TIMEOUT_SECONDS = 300

Notifier = Callable[[str, str], None]
log = logging.getLogger("viska.dictation")

_MACOS_FFMPEG_PATHS = (
    Path("/opt/homebrew/bin/ffmpeg"),
    Path("/usr/local/bin/ffmpeg"),
    Path("/opt/local/bin/ffmpeg"),
)


@dataclass
class _EngineLoad:
    """One asynchronous local-model load shared by dictation workers."""

    key: tuple[str, ...]
    engine: Any
    done: threading.Event
    started_at: float
    load_seconds: float = 0.0
    error: Exception | None = None
    discarded: bool = False


@dataclass(frozen=True)
class _TranscriptionJob:
    """One immutable transcription request, independent of live UI settings."""

    id: int
    is_live_recording: bool
    engine_id: str
    model: CatalogModel | None
    model_directory: Path
    threads: int
    device: str
    language: str
    preview: bool
    vad_enabled: bool
    filter_subtitle_phrases: bool = True


class _JobCancelled(Exception):
    """An in-flight job was invalidated during application shutdown."""


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK))


def _resolve_ffmpeg() -> str | None:
    """Find FFmpeg in a frozen Windows bundle, PATH, or macOS package paths."""
    if sys.platform == "win32":
        frozen_root = getattr(sys, "_MEIPASS", None)
        if frozen_root:
            bundled = Path(frozen_root) / "ffmpeg" / "ffmpeg.exe"
            if _is_executable_file(bundled):
                return str(bundled)
    from_path = shutil.which("ffmpeg")
    if from_path is not None and _is_executable_file(Path(from_path)):
        return from_path
    if sys.platform == "darwin":
        for path in _MACOS_FFMPEG_PATHS:
            if _is_executable_file(path):
                return str(path)
    return None


class DictationService(QObject):
    partialText = Signal(str)  # accumulated transcript of the utterance in flight
    finalText = Signal(str)
    # Keeps the public finalText signal stable while letting the shell route
    # recording and file-import results differently.
    finalTextForDelivery = Signal(str, bool)  # text, came_from_live_recording
    deliveryAborted = Signal(bool)  # came_from_live_recording
    levelChanged = Signal(float)
    errorOccurred = Signal(str, str)  # message, fix hint
    modelStatusChanged = Signal()
    latestRecordingChanged = Signal()
    preparingDelivery = Signal()  # capture an external macOS paste target
    recordingProofreadChoiceChanged = Signal()  # per-recording override armed/changed at start

    _workDone = Signal(int, str, str, str)  # job id, text, error, hint (worker → GUI)

    def __init__(
        self,
        controller: AppController,
        settings: SettingsService,
        tracker: Any = None,  # UsageTracker; writes only when the user opted in
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._settings = settings
        self._tracker = tracker
        self._cues = CuePlayer(self)
        self._recorder: Any = None
        self._engine: Any = None
        self._engine_key: tuple[str, ...] | None = None
        self._engine_lock = threading.RLock()
        self._engine_loads: dict[tuple[str, ...], _EngineLoad] = {}
        self._desired_engine_key: tuple[str, ...] | None = None
        self._retired_engines: list[Any] = []
        self._engine_users: dict[int, int] = {}
        self._recording_prewarm: _EngineLoad | None = None
        self._vad: Any = None
        self._frames: Any = None
        self._autostop: Any = None
        self._worker: threading.Thread | None = None
        self._job_lock = threading.Lock()
        self._active_job: _TranscriptionJob | None = None
        self._next_job_id = 0
        self._shutting_down = False
        self._level = 0.0
        self._last_recording: Any = None
        # None = follow the automatic-proofread switch; set at the start of a
        # recording by toggleAlternate(), and read back at delivery time.
        self._proofread_override: bool | None = None
        self._audio_file_chooser = NativeAudioFileChooser(self)
        self.notifier: Notifier | None = None
        self._workDone.connect(self._on_work_done)
        settings.modelIdChanged.connect(self._on_local_engine_setting_changed)
        settings.engineChanged.connect(self._on_engine_setting_changed)
        settings.activeLanguageChanged.connect(self._on_local_engine_setting_changed)
        settings.languageModelsChanged.connect(self._on_local_engine_setting_changed)
        settings.sttDeviceChanged.connect(self._on_local_engine_setting_changed)

    def _on_engine_setting_changed(self, _engine_id: str) -> None:
        self._invalidate_engine()
        self.modelStatusChanged.emit()

    def _on_local_engine_setting_changed(self, *_args: object) -> None:
        """Discard a loaded/prewarming model when its local configuration changes."""
        self._invalidate_engine()
        self.modelStatusChanged.emit()

    def _set_level(self, level: float) -> None:
        self._level = level
        self.levelChanged.emit(level)

    def _get_level(self) -> float:
        return self._level

    level = Property(float, _get_level, notify=levelChanged)

    # -- model status ----------------------------------------------------

    def current_model(self) -> CatalogModel | None:
        directory = models_dir(self._settings.models_dir_value())
        catalog = load_catalog()
        # The language→model mapping wins (S5-8): the active language picks
        # its assigned model when it is installed.
        active = self._settings.active_language_value()
        mapped_id = self._settings.language_model_for(active)
        if mapped_id:
            mapped = catalog.by_id(mapped_id)
            if (mapped is not None and mapped.supports_language(active)
                    and is_installed(mapped, directory)):
                return mapped
        return select_model(
            catalog,
            directory,
            preferred_id=cast(str, self._settings.modelId),
            language_hint=active or cast(str, self._settings.languageHint),
            require_language=True,
        )

    def transcription_language(self) -> str:
        """Honor a legacy explicit hint until the user selects a dictation language."""
        hint = cast(str, self._settings.languageHint)
        if hint not in ("", "auto"):
            return hint
        active = self._settings.active_language_value()
        if active == "auto":
            return "auto"
        return active or "auto"

    def _get_model_name(self) -> str:
        engine_id = self._settings.engine_value()
        if engine_id != "local":
            from viska.core.engines.cloud import CLOUD_ENGINES

            cls = CLOUD_ENGINES.get(engine_id)
            return f"{cls.name} — {cls.default_model}" if cls else ""
        model = self.current_model()
        return model.name if model is not None else ""

    def _get_is_cloud(self) -> bool:
        return self._settings.engine_value() != "local"

    modelName = Property(str, _get_model_name, notify=modelStatusChanged)
    isCloud = Property(bool, _get_is_cloud, notify=modelStatusChanged)

    def diagnostics_status(self) -> tuple[str, str]:
        """Return an allowlisted engine identity/status without error details."""
        engine_id = self._settings.engine_value()
        with self._engine_lock:
            loaded = self._engine is not None
            loading = bool(self._engine_loads)
        if engine_id != "local":
            return engine_id, "ready" if loaded else "configured"
        model = self.current_model()
        if model is None:
            return "local", "unavailable"
        if loaded:
            return model.engine, "ready"
        if loading:
            return model.engine, "loading"
        return model.engine, "available"

    def _get_has_last_recording(self) -> bool:
        return bool(
            self._last_recording is not None
            and getattr(self._last_recording, "size", 0) >= MIN_UTTERANCE_SECONDS * 16_000
        )

    hasLastRecording = Property(bool, _get_has_last_recording, notify=latestRecordingChanged)

    def proofread_override_for_recording(self) -> bool | None:
        """The per-recording proofread override captured at start; None follows the switch."""
        return self._proofread_override

    def _get_recording_overrides_proofread(self) -> bool:
        return self._proofread_override is not None

    def _get_recording_proofreads(self) -> bool:
        if self._proofread_override is not None:
            return self._proofread_override
        return self._settings.proofread_auto_value()

    # For a badge in the UI: whether the current/last-started recording uses
    # the alternate (Shift double-tap / ctrl+alt+shift+d) choice, and what
    # that choice resolves to.
    recordingOverridesProofread = Property(
        bool, _get_recording_overrides_proofread, notify=recordingProofreadChoiceChanged
    )
    recordingProofreads = Property(
        bool, _get_recording_proofreads, notify=recordingProofreadChoiceChanged
    )

    @Slot()
    def refreshModelStatus(self) -> None:
        self.modelStatusChanged.emit()

    def _begin_job(
        self, is_live_recording: bool, engine_id: str, model: CatalogModel | None
    ) -> _TranscriptionJob | None:
        """Snapshot dispatch settings and reserve the single worker slot."""
        with self._job_lock:
            if self._shutting_down or self._active_job is not None:
                return None
            self._next_job_id += 1
            job = _TranscriptionJob(
                id=self._next_job_id,
                is_live_recording=is_live_recording,
                engine_id=engine_id,
                model=model,
                model_directory=models_dir(self._settings.models_dir_value()),
                threads=self._settings.stt_threads_value(),
                device=self._settings.stt_device_value(),
                language=self.transcription_language(),
                preview=self._settings.transcription_mode_value() == "streaming",
                vad_enabled=bool(self._settings.vadEnabled),
                filter_subtitle_phrases=bool(self._settings.filterSubtitlePhrases),
            )
            self._active_job = job
            return job

    def _has_active_job(self) -> bool:
        with self._job_lock:
            return self._shutting_down or self._active_job is not None

    def _is_active_job(self, job: _TranscriptionJob) -> bool:
        with self._job_lock:
            return not self._shutting_down and self._active_job is job

    @staticmethod
    def _uses_edge_vad(job: _TranscriptionJob) -> bool:
        if not (job.is_live_recording and job.vad_enabled):
            return False
        if job.engine_id != "local":
            # Cloud STT: trimming silent edges also shortens the paid upload.
            return True
        return job.model is not None and job.model.engine in ("whispercpp", "fasterwhisper")

    # -- recording -------------------------------------------------------

    @Slot()
    def toggle(self) -> None:
        if self._controller.app_state is AppState.LISTENING:
            self.stopListening()
        else:
            self.startListening()

    @Slot()
    def toggleAlternate(self) -> None:
        """Record with the OPPOSITE of the automatic-proofread switch.

        The choice is made when recording starts; stopping this recording
        with either hotkey keeps that choice (stopListening never touches
        the override).
        """
        if self._controller.app_state is AppState.LISTENING:
            self.stopListening()
        else:
            self._start_listening(not self._settings.proofread_auto_value())

    @Slot()
    def startListening(self) -> None:
        self._start_listening(None)

    def _start_listening(self, proofread_override: bool | None) -> None:
        if self._has_active_job() or self._controller.app_state in (
            AppState.LISTENING,
            AppState.TRANSCRIBING,
        ):
            return
        self._proofread_override = proofread_override
        self.recordingProofreadChoiceChanged.emit()
        model = self.current_model() if self._settings.engine_value() == "local" else None
        if self._settings.engine_value() == "local" and model is None:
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
        log.info("capture_started")
        # Loading a local model can take several seconds for medium/large
        # variants. Do it only after audio capture is live, on a worker, so
        # the record button and first samples are never delayed by model I/O.
        self._recording_prewarm = self._prewarm_local_engine(model) if model is not None else None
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
        if (
            self._controller.app_state is not AppState.LISTENING
            or self._vad is None
            or self._autostop is None
        ):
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
        log.info("capture_stopped audio_seconds=%.2f", utterance.size / TARGET_RATE)
        if self._settings.soundCues:
            self._cues.play("stop")
        if utterance.size < MIN_UTTERANCE_SECONDS * 16_000:
            self._controller.reset()  # too short to mean anything
            return
        self._last_recording = utterance.copy()
        self.latestRecordingChanged.emit()
        engine_id = self._settings.engine_value()
        model = self.current_model() if engine_id == "local" else None
        prewarm = self._recording_prewarm
        self._recording_prewarm = None
        if engine_id == "local" and model is None:
            self._controller.reset()
            return
        job = self._begin_job(True, engine_id, model)
        if job is None:
            self._controller.reset()
            return
        self.preparingDelivery.emit()
        self._controller.startTranscribing()
        self._worker = threading.Thread(
            target=self._transcribe, args=(utterance, job, prewarm), daemon=True
        )
        self._worker.start()

    @Slot(str, result=bool)
    def transcribeAudioFile(self, source: str) -> bool:
        if self._has_active_job() or self._controller.app_state in (
            AppState.LISTENING,
            AppState.TRANSCRIBING,
        ):
            self.errorOccurred.emit(
                self.tr("Viska is busy"),
                self.tr("Stop the current recording or wait for transcription to finish."),
            )
            return False
        path = self._input_path(source)
        if path is None or not path.is_file():
            self.errorOccurred.emit(
                self.tr("Audio file not found"),
                self.tr("Choose an existing audio file."),
            )
            return False
        engine_id = self._settings.engine_value()
        model = self.current_model() if engine_id == "local" else None
        if engine_id == "local" and model is None:
            self._controller.fail()
            self.errorOccurred.emit(
                self.tr("No speech model installed"),
                self.tr("Run the setup guide or download a model first."),
            )
            return False
        job = self._begin_job(False, engine_id, model)
        if job is None:
            self.errorOccurred.emit(
                self.tr("Viska is busy"),
                self.tr("Stop the current recording or wait for transcription to finish."),
            )
            return False
        self._controller.startTranscribing()
        self._worker = threading.Thread(
            target=self._transcribe_file, args=(path, job), daemon=True
        )
        self._worker.start()
        return True

    @Slot(str, str, result=bool)
    def chooseAudioFileForTranscription(self, folder: str, title: str) -> bool:
        if self._has_active_job() or self._controller.app_state in (
            AppState.LISTENING,
            AppState.TRANSCRIBING,
        ):
            self.errorOccurred.emit(
                self.tr("Viska is busy"),
                self.tr("Stop the current recording or wait for transcription to finish."),
            )
            return False
        selected = self._audio_file_chooser.open(title, folder)
        return bool(selected and self.transcribeAudioFile(selected))

    @Slot(str, str, result=bool)
    def saveLastRecording(self, target: str, fmt: str = "wav") -> bool:
        if not self.hasLastRecording:
            self.errorOccurred.emit(
                self.tr("No recording available"),
                self.tr("Record something first, then save the latest recording."),
            )
            return False
        requested_format = fmt.lower().strip()
        if requested_format not in ("ogg", "wav"):
            self.errorOccurred.emit(
                self.tr("Unsupported recording format"),
                self.tr("Choose WAV or OGG."),
            )
            return False
        path = self._export_path(target, requested_format)
        if path is None:
            self.errorOccurred.emit(self.tr("Choose a file name for the recording."), "")
            return False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if requested_format == "ogg":
                self._write_ogg(path, self._last_recording)
            else:
                self._write_wav(path, self._last_recording)
        except Exception as exc:
            self.errorOccurred.emit(str(exc), self.tr("Pick another location and try again."))
            return False
        if self._settings.notificationsEnabled and self.notifier is not None:
            self.notifier(self.tr("Recording saved"), str(path))
        return True

    def _input_path(self, source: str) -> Path | None:
        cleaned = (source or "").strip()
        if not cleaned:
            return None
        if cleaned.startswith("file:"):
            local = QUrl(cleaned).toLocalFile()
            if not local:
                return None
            cleaned = local
        return Path(cleaned).expanduser()

    def _export_path(self, target: str, fmt: str) -> Path | None:
        cleaned = (target or "").strip()
        if not cleaned:
            return None
        if cleaned.startswith("file:"):
            local = QUrl(cleaned).toLocalFile()
            if not local:
                return None
            cleaned = local
        path = Path(cleaned).expanduser()
        suffix = f".{fmt}"
        if path.suffix.lower() not in (".ogg", ".wav"):
            path = path.with_suffix(suffix)
        return path

    def _write_wav(self, path: Path, audio: Any) -> None:
        import numpy as np

        pcm = np.clip(audio.astype(np.float32, copy=False), -1.0, 1.0)
        pcm16 = (pcm * 32767.0).astype("<i2")
        with NamedTemporaryFile(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, delete=False
        ) as tmp:
            temporary_path = Path(tmp.name)
        try:
            with wave.open(str(temporary_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16_000)
                wf.writeframes(pcm16.tobytes())
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)

    def _write_ogg(self, path: Path, audio: Any) -> None:
        ffmpeg = _resolve_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError(self.tr("FFmpeg is required for OGG export. Install ffmpeg."))
        with NamedTemporaryFile(
            prefix=f".{path.name}.", suffix=".wav", dir=path.parent, delete=False
        ) as tmp:
            wav_path = Path(tmp.name)
        output_path: Path | None = None
        try:
            with NamedTemporaryFile(
                prefix=f".{path.name}.", suffix=".ogg", dir=path.parent, delete=False
            ) as tmp:
                output_path = Path(tmp.name)
            self._write_wav(wav_path, audio)
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(wav_path),
                    "-c:a",
                    "libopus",
                    "-b:a",
                    "48k",
                    str(output_path),
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=FFMPEG_EXPORT_TIMEOUT_SECONDS,
                **_no_console_subprocess_kwargs(),
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()
                raise RuntimeError(detail or self.tr("FFmpeg failed to export OGG."))
            os.replace(output_path, path)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(self.tr("FFmpeg failed to export OGG.")) from exc
        finally:
            wav_path.unlink(missing_ok=True)
            if output_path is not None:
                output_path.unlink(missing_ok=True)

    def _decode_audio_file(self, path: Path) -> Any:
        ffmpeg = _resolve_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError(self.tr("FFmpeg is required to import audio files."))
        try:
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(path.resolve()),
                    "-f",
                    "f32le",
                    "-acodec",
                    "pcm_f32le",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "pipe:1",
                ],
                check=False,
                capture_output=True,
                timeout=FFMPEG_DECODE_TIMEOUT_SECONDS,
                **_no_console_subprocess_kwargs(),
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(self.tr("Could not decode the audio file.")) from exc
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(detail or self.tr("Could not decode the audio file."))
        import numpy as np

        audio = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32, copy=True)
        if audio.size < MIN_UTTERANCE_SECONDS * 16_000:
            raise RuntimeError(self.tr("The audio file is too short to transcribe."))
        return audio

    # -- transcription (worker thread) ------------------------------------

    def _transcribe_file(self, path: Path, job: _TranscriptionJob) -> None:
        try:
            audio = self._decode_audio_file(path)
            if not self._is_active_job(job):
                return
            self._last_recording = audio.copy()
            self.latestRecordingChanged.emit()
        except Exception as exc:
            if self._is_active_job(job):
                self._workDone.emit(job.id, "", str(exc), self.tr("Choose another audio file."))
            return
        self._transcribe(audio, job)

    @staticmethod
    def _local_engine_key(
        model: CatalogModel, threads: int, device: str, directory: Path
    ) -> tuple[str, ...]:
        return (
            "local",
            model.id,
            str(threads),
            device,
            str(directory.resolve()),
        )

    def _new_local_engine(
        self, model: CatalogModel, threads: int, device: str, directory: Path
    ) -> Any:
        """Construct, but do not load, an engine from one settings snapshot."""
        path = model_path(model, directory)
        if model.engine == "parakeet":
            from viska.core.engines.nvidia import ParakeetEngine

            return ParakeetEngine(model)
        if model.engine == "canary":
            from viska.core.engines.nvidia import CanaryEngine

            return CanaryEngine(model)
        if model.engine == "nemotron":
            from viska.core.engines.nemotron import NemotronAsrEngine

            return NemotronAsrEngine(path, threads=threads)
        if model.engine == "fasterwhisper":
            from viska.core.engines.fasterwhisper import FasterWhisperEngine

            return FasterWhisperEngine(path, threads=threads, device=device)
        from viska.core.engines.whispercpp import WhisperCppEngine

        return WhisperCppEngine(path, threads=threads, device=device)

    def _prewarm_local_engine(self, model: CatalogModel) -> _EngineLoad | None:
        """Start loading the selected local model without blocking recording."""
        return self._start_local_engine_load(model)

    def _start_local_engine_load(
        self,
        model: CatalogModel,
        threads: int | None = None,
        device: str | None = None,
        directory: Path | None = None,
    ) -> _EngineLoad | None:
        """Return the one shared load job for ``model``, starting it if needed."""
        threads = self._settings.stt_threads_value() if threads is None else threads
        device = self._settings.stt_device_value() if device is None else device
        if directory is None:
            directory = models_dir(self._settings.models_dir_value())
        key = self._local_engine_key(model, threads, device, directory)
        unload_now: list[Any] = []
        with self._engine_lock:
            if self._shutting_down:
                raise _JobCancelled
            if self._engine is not None and self._engine_key == key:
                self._desired_engine_key = key
                return None
            existing = self._engine_loads.get(key)
            if existing is not None and not existing.discarded:
                self._desired_engine_key = key
                return existing
            unload_now = self._retire_current_engine_locked()
            engine = self._new_local_engine(model, threads, device, directory)
            self._desired_engine_key = key
            load = _EngineLoad(
                key=key,
                engine=engine,
                done=threading.Event(),
                started_at=time.perf_counter(),
            )
            self._engine_loads[key] = load
        self._unload_engines(unload_now)
        threading.Thread(target=self._load_local_engine, args=(load,), daemon=True).start()
        return load

    def _load_local_engine(self, load: _EngineLoad) -> None:
        """Run the expensive load outside the GUI thread and publish it atomically."""
        try:
            load.engine.load()
        except Exception as exc:
            load.error = exc
            log.info("model_prewarm_failed key=%s error=%s", load.key, exc)
        finally:
            load.load_seconds = time.perf_counter() - load.started_at

        unload_now: list[Any] = []
        with self._engine_lock:
            if self._engine_loads.get(load.key) is load:
                del self._engine_loads[load.key]
            if (
                load.error is None
                and not self._shutting_down
                and not load.discarded
                and load.key == self._desired_engine_key
                and self._engine is None
            ):
                self._engine = load.engine
                self._engine_key = load.key
            elif load.error is None:
                unload_now.append(load.engine)
            load.done.set()
        self._unload_engines(unload_now)

    def _wait_for_local_engine(
        self,
        model: CatalogModel,
        prewarm: _EngineLoad | None = None,
        *,
        threads: int | None = None,
        device: str | None = None,
        directory: Path | None = None,
        cancelled: Callable[[], bool] | None = None,
        reserve: bool = False,
    ) -> tuple[Any, float, float]:
        """Get a local engine, waiting for the recording's shared prewarm if needed."""
        threads = self._settings.stt_threads_value() if threads is None else threads
        device = self._settings.stt_device_value() if device is None else device
        if directory is None:
            directory = models_dir(self._settings.models_dir_value())
        key = self._local_engine_key(model, threads, device, directory)
        if cancelled is not None and cancelled():
            raise _JobCancelled
        load = prewarm if prewarm is not None and prewarm.key == key else None
        if load is None:
            load = self._start_local_engine_load(model, threads, device, directory)
        if load is None:
            with self._engine_lock:
                if self._engine is not None and self._engine_key == key:
                    if reserve:
                        self._reserve_engine_locked(self._engine)
                    return self._engine, 0.0, 0.0
            return self._wait_for_local_engine(
                model,
                threads=threads,
                device=device,
                directory=directory,
                cancelled=cancelled,
                reserve=reserve,
            )

        wait_started = time.perf_counter()
        while not load.done.wait(timeout=0.1):
            if cancelled is not None and cancelled():
                raise _JobCancelled
        wait_seconds = time.perf_counter() - wait_started
        if cancelled is not None and cancelled():
            raise _JobCancelled
        if load.error is not None:
            raise load.error
        if load.discarded:
            return self._wait_for_local_engine(
                model,
                threads=threads,
                device=device,
                directory=directory,
                cancelled=cancelled,
                reserve=reserve,
            )
        with self._engine_lock:
            if self._engine is load.engine and self._engine_key == key:
                if reserve:
                    self._reserve_engine_locked(load.engine)
                return load.engine, load.load_seconds, wait_seconds
        return self._wait_for_local_engine(
            model,
            threads=threads,
            device=device,
            directory=directory,
            cancelled=cancelled,
            reserve=reserve,
        )

    def _retire_current_engine_locked(self) -> list[Any]:
        """Detach the cached engine; active transcriptions release it later."""
        engine = self._engine
        self._engine = None
        self._engine_key = None
        if engine is None:
            return []
        if self._engine_users.get(id(engine), 0):
            self._retired_engines.append(engine)
            return []
        return [engine]

    def _invalidate_engine(self) -> None:
        """Retire loaded/prewarming engines after any engine-affecting setting change."""
        with self._engine_lock:
            self._desired_engine_key = None
            if self._recording_prewarm is not None:
                self._recording_prewarm.discarded = True
            for key, load in tuple(self._engine_loads.items()):
                load.discarded = True
                del self._engine_loads[key]
            unload_now = self._retire_current_engine_locked()
        self._unload_engines(unload_now)

    def _reserve_engine(self, engine: Any) -> None:
        with self._engine_lock:
            self._reserve_engine_locked(engine)

    def _reserve_engine_locked(self, engine: Any) -> None:
        engine_id = id(engine)
        self._engine_users[engine_id] = self._engine_users.get(engine_id, 0) + 1

    def _release_engine(self, engine: Any) -> None:
        unload_now: list[Any] = []
        with self._engine_lock:
            engine_id = id(engine)
            remaining = self._engine_users.get(engine_id, 1) - 1
            if remaining > 0:
                self._engine_users[engine_id] = remaining
            else:
                self._engine_users.pop(engine_id, None)
                for retired in tuple(self._retired_engines):
                    if retired is engine:
                        self._retired_engines.remove(retired)
                        unload_now.append(retired)
                        break
        self._unload_engines(unload_now)

    @staticmethod
    def _unload_engines(engines: list[Any]) -> None:
        for engine in engines:
            try:
                engine.unload()
            except Exception:
                log.exception("engine_unload_failed engine=%s", getattr(engine, "id", "unknown"))

    def _ensure_engine(self, model: CatalogModel | None) -> Any:
        engine_id = self._settings.engine_value()
        if engine_id != "local":
            return self._ensure_cloud_engine(engine_id)
        assert model is not None  # guarded in stopListening
        return self._wait_for_local_engine(model)[0]

    def _new_cloud_engine(self, engine_id: str) -> Any:
        from viska.core import secrets
        from viska.core.engines.base import EngineUnavailable
        from viska.core.engines.cloud import CLOUD_ENGINES

        cls = CLOUD_ENGINES.get(engine_id)
        if cls is None:
            raise EngineUnavailable(
                f"unknown engine: {engine_id}",
                hint=self.tr("Pick an engine in the selector."),
            )
        api_key = secrets.get_key(engine_id)
        if not api_key:
            raise EngineUnavailable(
                f"no API key stored for {cls.name}",
                hint=self.tr("Add one under Cloud providers."),
            )
        engine = cls(api_key)
        engine.load()
        return engine

    def _ensure_cloud_engine(self, engine_id: str) -> Any:
        """Get a cached cloud engine without holding the engine lock during load."""
        key: tuple[str, ...] = ("cloud", engine_id)
        with self._engine_lock:
            if self._engine is not None and self._engine_key == key:
                return self._engine
        created = self._new_cloud_engine(engine_id)
        unload_now: list[Any] = []
        with self._engine_lock:
            if self._engine is not None and self._engine_key == key:
                unload_now.append(created)
                engine = self._engine
            else:
                unload_now = self._retire_current_engine_locked()
                self._engine = created
                self._engine_key = key
                engine = created
        self._unload_engines(unload_now)
        return engine

    def _acquire_cloud_engine(
        self, engine_id: str, cancelled: Callable[[], bool]
    ) -> Any:
        """Get and reserve a cloud engine atomically with respect to retirement."""
        key: tuple[str, ...] = ("cloud", engine_id)
        with self._engine_lock:
            if self._engine is not None and self._engine_key == key:
                if cancelled():
                    raise _JobCancelled
                self._reserve_engine_locked(self._engine)
                return self._engine
        created = self._new_cloud_engine(engine_id)
        if cancelled():
            self._unload_engines([created])
            raise _JobCancelled
        unload_now: list[Any] = []
        with self._engine_lock:
            if cancelled():
                unload_now.append(created)
                engine = None
            elif self._engine is not None and self._engine_key == key:
                unload_now.append(created)
                engine = self._engine
                self._reserve_engine_locked(engine)
            else:
                unload_now = self._retire_current_engine_locked()
                self._engine = created
                self._engine_key = key
                self._reserve_engine_locked(created)
                engine = created
        self._unload_engines(unload_now)
        if engine is None:
            raise _JobCancelled
        return engine

    def _transcribe(
        self,
        audio: Any,
        job: _TranscriptionJob,
        prewarm: _EngineLoad | None = None,
    ) -> None:
        pipeline_started = time.perf_counter()
        engine: Any = None
        original_audio = audio
        try:
            if not self._is_active_job(job):
                raise _JobCancelled
            if self._uses_edge_vad(job):
                from viska.core.vad import create_silero_vad, trim_silence_edges

                original_seconds = audio.size / TARGET_RATE
                audio, detector = trim_silence_edges(
                    audio,
                    create_silero_vad(),
                    cancelled=lambda: not self._is_active_job(job),
                )
                if detector == "cancelled" or not self._is_active_job(job):
                    raise _JobCancelled
                retained_seconds = (
                    audio.size / TARGET_RATE if audio is not None else 0.0
                )
                if audio is None:
                    log.info(
                        "edge_vad_no_speech original_seconds=%.2f retained_seconds=%.2f "
                        "detector=%s",
                        original_seconds,
                        retained_seconds,
                        detector,
                    )
                    if self._is_active_job(job):
                        self._workDone.emit(job.id, "", "", "")
                    return
                if retained_seconds < original_seconds:
                    log.info(
                        "edge_vad_trimmed original_seconds=%.2f retained_seconds=%.2f "
                        "detector=%s",
                        original_seconds,
                        retained_seconds,
                        detector,
                    )
            if job.engine_id == "local":
                assert job.model is not None  # guarded by the caller
                engine, model_load_seconds, engine_wait_seconds = self._wait_for_local_engine(
                    job.model,
                    prewarm,
                    threads=job.threads,
                    device=job.device,
                    directory=job.model_directory,
                    cancelled=lambda: not self._is_active_job(job),
                    reserve=True,
                )
            else:
                if not self._is_active_job(job):
                    raise _JobCancelled
                engine = self._acquire_cloud_engine(
                    job.engine_id, lambda: not self._is_active_job(job)
                )
                model_load_seconds = 0.0
                engine_wait_seconds = 0.0
            parts: list[str] = []
            last_preview_emit = 0.0

            def emit_preview(force: bool = False) -> None:
                nonlocal last_preview_emit
                now = time.monotonic()
                if not force and now - last_preview_emit < PREVIEW_EMIT_INTERVAL_SECONDS:
                    return
                if not self._is_active_job(job):
                    return
                last_preview_emit = now
                self.partialText.emit(strip_non_speech(" ".join(parts)))

            def on_segment(segment: Segment) -> None:
                parts.append(segment.text)
                emit_preview()

            language = job.language
            preview = job.preview
            if not self._is_active_job(job):
                raise _JobCancelled
            log.info(
                "transcription_inference_started engine=%s audio_seconds=%.2f",
                getattr(engine, "id", "unknown"),
                original_audio.size / TARGET_RATE,
            )
            inference_started = time.perf_counter()
            result, chunk_count = _transcribe_with_long_form_chunks(
                engine,
                audio,
                language,
                on_segment if preview else None,
                emit_preview if preview else None,
            )
            if job.filter_subtitle_phrases:
                kept = drop_edge_hallucinations(result.segments)
                if len(kept) != len(result.segments):
                    log.info(
                        "edge_hallucinations_dropped count=%d",
                        len(result.segments) - len(kept),
                    )
                    result = TranscribeResult(segments=kept, language=result.language)
            inference_seconds = time.perf_counter() - inference_started
            pipeline_seconds = time.perf_counter() - pipeline_started
            audio_seconds = (
                float(original_audio.size) / TARGET_RATE
                if getattr(original_audio, "size", 0)
                else 0.0
            )
            realtime_factor = inference_seconds / audio_seconds if audio_seconds else 0.0
            log.info(
                "transcription_complete engine=%s requested_accelerator=%s "
                "active_accelerator=%s gpu_name=%s gpu_driver=%s fallback=%s "
                "model=%s audio_seconds=%.2f "
                "model_load_seconds=%.2f engine_wait_seconds=%.2f "
                "inference_seconds=%.2f pipeline_seconds=%.2f "
                "realtime_factor=%.3f chunks=%d",
                getattr(engine, "id", "unknown"),
                getattr(engine, "requested_accelerator", job.device),
                getattr(engine, "active_accelerator", "cpu"),
                getattr(engine, "accelerator_device", ""),
                getattr(engine, "accelerator_driver", ""),
                getattr(engine, "accelerator_fallback", ""),
                job.model.id if job.model is not None else "unknown",
                audio_seconds,
                model_load_seconds,
                engine_wait_seconds,
                inference_seconds,
                pipeline_seconds,
                realtime_factor,
                chunk_count,
            )
            if not self._is_active_job(job):
                return
            self._record_usage(engine, job.model, original_audio)
            if preview and result.text and self._is_active_job(job):
                self.partialText.emit(result.text)
            if self._is_active_job(job):
                self._workDone.emit(job.id, result.text, "", "")
        except _JobCancelled:
            pass
        except Exception as exc:
            hint = getattr(exc, "hint", "")
            if self._is_active_job(job):
                self._workDone.emit(job.id, "", str(exc), hint)
        finally:
            if engine is not None:
                self._release_engine(engine)

    def _record_usage(self, engine: Any, model: CatalogModel | None, audio: Any) -> None:
        if self._tracker is None or not self._settings.usage_tracking_enabled_value():
            return
        try:
            usage = getattr(engine, "last_usage", None)
            if usage is not None:  # cloud: provider-reported numbers
                self._tracker.record(
                    usage.provider,
                    usage.model,
                    usage.audio_ms,
                    usage.tokens_in,
                    usage.tokens_out,
                    usage.cost_uusd,
                )
            else:
                model_id = model.id if model is not None else "unknown"
                audio_ms = int(audio.size / (TARGET_RATE / 1000))
                self._tracker.record("local", model_id, audio_ms=audio_ms)
        except Exception:
            pass  # stats must never break dictation

    # -- back on the GUI thread -------------------------------------------

    def _on_work_done(self, job_id: int, text: str, error: str, hint: str) -> None:
        """Deliver the active job's result exactly once."""
        with self._job_lock:
            job = self._active_job
            if self._shutting_down or job is None or job.id != job_id:
                return
            self._active_job = None
            self._worker = None
        is_live_recording = job.is_live_recording
        if error:
            self._controller.fail()
            self.errorOccurred.emit(error, hint)
            self.deliveryAborted.emit(is_live_recording)
            if self._settings.soundCues:
                self._cues.play("error")
            return
        self._controller.reset()
        if text:
            self.finalText.emit(text)
            self.finalTextForDelivery.emit(text, is_live_recording)
        else:
            # A successful engine run can still produce no speech.  Its
            # captured target must never leak into the next dictation/import.
            self.deliveryAborted.emit(is_live_recording)

    def shutdown(self) -> None:
        with self._job_lock:
            self._shutting_down = True
            self._active_job = None
        if self._recorder is not None and self._recorder.is_recording:
            self._recorder.stop()
        self._recording_prewarm = None
        self._invalidate_engine()
        self._cues.shutdown()  # QtMultimedia must die before the app does


def _transcribe_with_long_form_chunks(
    engine: Any,
    audio: Any,
    language: str | None,
    on_segment: SegmentCallback | None = None,
    emit_preview: Callable[[bool], None] | None = None,
) -> tuple[TranscribeResult, int]:
    """Transcribe long local Whisper audio in bounded chunks split at pauses.

    whisper.cpp and faster-whisper both become noticeably slower and more memory
    hungry on multi-minute inputs because they decode a growing context. Keeping
    chunks bounded gives predictable latency while preserving the existing path
    for short utterances and engines that manage chunking themselves.
    """
    if not _should_chunk(engine, audio):
        return engine.transcribe(audio, language=language, on_segment=on_segment), 1

    accepted_segments: list[Segment] = []
    detected_language: str | None = None
    bounds = _plan_long_form_chunks(audio)

    for start, end in bounds:
        chunk = audio[start:end]
        offset_ms = int(start * 1000 / TARGET_RATE)
        chunk_segments: list[Segment] = []

        def on_chunk_segment(
            segment: Segment,
            *,
            current_offset_ms: int = offset_ms,
            current_chunk_segments: list[Segment] = chunk_segments,
        ) -> None:
            adjusted = _offset_segment(segment, current_offset_ms)
            accepted_segments.append(adjusted)
            current_chunk_segments.append(adjusted)
            if on_segment is not None:
                on_segment(adjusted)

        result = engine.transcribe(
            chunk,
            language=language,
            on_segment=on_chunk_segment if on_segment is not None else None,
        )
        detected_language = detected_language or result.language
        if on_segment is None:
            for segment in result.segments:
                adjusted = _offset_segment(segment, offset_ms)
                accepted_segments.append(adjusted)
                chunk_segments.append(adjusted)
        if emit_preview is not None and chunk_segments:
            emit_preview(True)
    chunk_count = len(bounds)

    result_language = None if language in (None, "", "auto") else language
    return (
        TranscribeResult(segments=accepted_segments, language=result_language or detected_language),
        max(chunk_count, 1),
    )


def _should_chunk(engine: Any, audio: Any) -> bool:
    if getattr(engine, "id", "") not in {"whispercpp", "fasterwhisper"}:
        return False
    size = int(getattr(audio, "size", 0))
    return size > LONG_FORM_THRESHOLD_SECONDS * TARGET_RATE


def _plan_long_form_chunks(audio: Any) -> list[tuple[int, int]]:
    """Split long audio at pauses into chunks of at most the configured length."""
    import numpy as np

    total = int(audio.size)
    limit = LONG_FORM_CHUNK_SECONDS * TARGET_RATE
    search = LONG_FORM_CUT_SEARCH_SECONDS * TARGET_RATE
    window = LONG_FORM_CUT_WINDOW_MS * TARGET_RATE // 1000
    hop = LONG_FORM_CUT_HOP_MS * TARGET_RATE // 1000
    bounds: list[tuple[int, int]] = []
    start = 0
    while total - start > limit:
        region = np.asarray(audio[start + limit - search : start + limit], dtype=np.float32)
        squared = np.concatenate(([0.0], np.cumsum(region.astype(np.float64) ** 2)))
        offsets = np.arange(0, region.size - window + 1, hop)
        energy = squared[offsets + window] - squared[offsets]
        # Prefer the latest of equally quiet windows so chunks stay long.
        best = int(offsets[len(energy) - 1 - int(np.argmin(energy[::-1]))])
        cut = start + limit - search + best + window // 2
        bounds.append((start, cut))
        start = cut
    if bounds and total - start < LONG_FORM_MIN_TAIL_SECONDS * TARGET_RATE:
        # A few seconds of trailing air alone is exactly what Whisper
        # hallucinates on; the chunk limit is soft, so fold it into the last one.
        bounds[-1] = (bounds[-1][0], total)
    else:
        bounds.append((start, total))
    return bounds


def _offset_segment(segment: Segment, offset_ms: int) -> Segment:
    return Segment(segment.text, segment.t0_ms + offset_ms, segment.t1_ms + offset_ms)

