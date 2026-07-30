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
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, cast

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication

from viska.core.audio import TARGET_RATE
from viska.core.engines.base import Segment, SegmentCallback, TranscribeResult, strip_non_speech
from viska.core.filechooser import NativeAudioFileChooser
from viska.core.models.catalog import CatalogModel, load_catalog
from viska.core.models.registry import is_installed, model_path, models_dir, select_model
from viska.core.settings import SettingsService
from viska.core.sounds import CuePlayer
from viska.core.state import AppController, AppState

MIN_UTTERANCE_SECONDS = 0.3
LONG_FORM_THRESHOLD_SECONDS = 120
LONG_FORM_CHUNK_SECONDS = 60
LONG_FORM_OVERLAP_SECONDS = 2
PREVIEW_EMIT_INTERVAL_SECONDS = 0.25

Notifier = Callable[[str, str], None]
log = logging.getLogger("viska.dictation")

_MACOS_FFMPEG_PATHS = (
    Path("/opt/homebrew/bin/ffmpeg"),
    Path("/usr/local/bin/ffmpeg"),
    Path("/opt/local/bin/ffmpeg"),
)


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _resolve_ffmpeg() -> str | None:
    """Find FFmpeg, including common package-manager paths for macOS app bundles."""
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
    levelChanged = Signal(float)
    errorOccurred = Signal(str, str)  # message, fix hint
    modelStatusChanged = Signal()
    latestRecordingChanged = Signal()

    _workDone = Signal(str, str, str)  # text, error, hint (worker → GUI thread)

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
        self._vad: Any = None
        self._frames: Any = None
        self._autostop: Any = None
        self._worker: threading.Thread | None = None
        self._level = 0.0
        self._last_recording: Any = None
        self._audio_file_chooser = NativeAudioFileChooser(self)
        self.notifier: Notifier | None = None
        self._workDone.connect(self._on_work_done)
        settings.modelIdChanged.connect(lambda _: self.modelStatusChanged.emit())
        settings.engineChanged.connect(self._on_engine_setting_changed)
        settings.activeLanguageChanged.connect(lambda _: self.modelStatusChanged.emit())
        settings.languageModelsChanged.connect(self.modelStatusChanged)

    def _on_engine_setting_changed(self, _engine_id: str) -> None:
        if self._engine is not None:
            self._engine.unload()
            self._engine = None
            self._engine_key = None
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
            if mapped is not None and is_installed(mapped, directory):
                return mapped
        return select_model(
            catalog,
            directory,
            preferred_id=cast(str, self._settings.modelId),
            language_hint=active or cast(str, self._settings.languageHint),
        )

    def transcription_language(self) -> str:
        """The hint sent to engines: explicit override beats the toggle."""
        hint = cast(str, self._settings.languageHint)
        if hint not in ("", "auto"):
            return hint
        active = self._settings.active_language_value()
        # "ml" (multilingual) → auto-detect; sv/en → pass through to the engine.
        if active == "ml":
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

    def _get_has_last_recording(self) -> bool:
        return bool(
            self._last_recording is not None
            and getattr(self._last_recording, "size", 0) >= MIN_UTTERANCE_SECONDS * 16_000
        )

    hasLastRecording = Property(bool, _get_has_last_recording, notify=latestRecordingChanged)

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
        if self._settings.engine_value() == "local" and self.current_model() is None:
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
        if self._settings.soundCues:
            self._cues.play("stop")
        if utterance.size < MIN_UTTERANCE_SECONDS * 16_000:
            self._controller.reset()  # too short to mean anything
            return
        self._last_recording = utterance.copy()
        self.latestRecordingChanged.emit()
        model = self.current_model() if self._settings.engine_value() == "local" else None
        if self._settings.engine_value() == "local" and model is None:
            self._controller.reset()
            return
        self._controller.startTranscribing()
        self._worker = threading.Thread(
            target=self._transcribe, args=(utterance, model), daemon=True
        )
        self._worker.start()

    @Slot(str, result=bool)
    def transcribeAudioFile(self, source: str) -> bool:
        if self._controller.app_state in (AppState.LISTENING, AppState.TRANSCRIBING):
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
        model = self.current_model() if self._settings.engine_value() == "local" else None
        if self._settings.engine_value() == "local" and model is None:
            self._controller.fail()
            self.errorOccurred.emit(
                self.tr("No speech model installed"),
                self.tr("Run the setup guide or download a model first."),
            )
            return False
        self._controller.startTranscribing()
        self._worker = threading.Thread(
            target=self._transcribe_file, args=(path, model), daemon=True
        )
        self._worker.start()
        return True

    @Slot(str, str, result=bool)
    def chooseAudioFileForTranscription(self, folder: str, title: str) -> bool:
        if self._controller.app_state in (AppState.LISTENING, AppState.TRANSCRIBING):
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
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16_000)
            wf.writeframes(pcm16.tobytes())

    def _write_ogg(self, path: Path, audio: Any) -> None:
        ffmpeg = _resolve_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError(self.tr("FFmpeg is required for OGG export. Install ffmpeg."))
        with NamedTemporaryFile(prefix="viska-recording-", suffix=".wav", delete=False) as tmp:
            wav_path = Path(tmp.name)
        try:
            self._write_wav(wav_path, audio)
            proc = subprocess.run(
                [
                    ffmpeg,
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
                    str(path),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()
                raise RuntimeError(detail or self.tr("FFmpeg failed to export OGG."))
        finally:
            wav_path.unlink(missing_ok=True)

    def _decode_audio_file(self, path: Path) -> Any:
        ffmpeg = _resolve_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError(self.tr("FFmpeg is required to import audio files."))
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(path),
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
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(detail or self.tr("Could not decode the audio file."))
        import numpy as np

        audio = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32, copy=True)
        if audio.size < MIN_UTTERANCE_SECONDS * 16_000:
            raise RuntimeError(self.tr("The audio file is too short to transcribe."))
        return audio

    # -- transcription (worker thread) ------------------------------------

    def _transcribe_file(self, path: Path, model: CatalogModel | None) -> None:
        try:
            audio = self._decode_audio_file(path)
            self._last_recording = audio.copy()
            self.latestRecordingChanged.emit()
        except Exception as exc:
            self._workDone.emit("", str(exc), self.tr("Choose another audio file."))
            return
        self._transcribe(audio, model)

    def _ensure_engine(self, model: CatalogModel | None) -> Any:
        engine_id = self._settings.engine_value()
        if engine_id != "local":
            return self._ensure_cloud_engine(engine_id)
        assert model is not None  # guarded in stopListening
        threads = self._settings.stt_threads_value()
        device = self._settings.stt_device_value()
        key: tuple[str, ...] = ("local", model.id, str(threads), device)
        if self._engine is not None and self._engine_key == key:
            return self._engine
        if self._engine is not None:
            self._engine.unload()
            self._engine = None
        directory = models_dir(self._settings.models_dir_value())
        path = model_path(model, directory)
        engine: Any
        if model.engine == "parakeet":
            from viska.core.engines.nvidia import ParakeetEngine

            engine = ParakeetEngine(model)
        elif model.engine == "canary":
            from viska.core.engines.nvidia import CanaryEngine

            engine = CanaryEngine(model)
        elif model.engine == "nemotron":
            from viska.core.engines.nemotron import NemotronAsrEngine

            engine = NemotronAsrEngine(path, threads=threads)
        elif model.engine == "fasterwhisper":
            from viska.core.engines.fasterwhisper import FasterWhisperEngine

            engine = FasterWhisperEngine(path, threads=threads, device=device)
        else:
            from viska.core.engines.whispercpp import WhisperCppEngine

            engine = WhisperCppEngine(path, threads=threads)
        engine.load()
        self._engine = engine
        self._engine_key = key
        return engine

    def _ensure_cloud_engine(self, engine_id: str) -> Any:
        from viska.core import secrets
        from viska.core.engines.base import EngineUnavailable
        from viska.core.engines.cloud import CLOUD_ENGINES

        key: tuple[str, ...] = ("cloud", engine_id)
        if self._engine is not None and self._engine_key == key:
            return self._engine
        if self._engine is not None:
            self._engine.unload()
            self._engine = None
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
        self._engine = engine
        self._engine_key = key
        return engine

    def _transcribe(self, audio: Any, model: CatalogModel | None) -> None:
        try:
            engine = self._ensure_engine(model)
            parts: list[str] = []
            last_preview_emit = 0.0

            def emit_preview(force: bool = False) -> None:
                nonlocal last_preview_emit
                now = time.monotonic()
                if not force and now - last_preview_emit < PREVIEW_EMIT_INTERVAL_SECONDS:
                    return
                last_preview_emit = now
                self.partialText.emit(strip_non_speech(" ".join(parts)))

            def on_segment(segment: Segment) -> None:
                parts.append(segment.text)
                emit_preview()

            language = self.transcription_language()
            preview = self._settings.transcription_mode_value() == "streaming"
            started = time.perf_counter()
            result, chunk_count = _transcribe_with_long_form_chunks(
                engine,
                audio,
                language,
                on_segment if preview else None,
                emit_preview if preview else None,
            )
            elapsed = time.perf_counter() - started
            audio_seconds = float(audio.size) / TARGET_RATE if getattr(audio, "size", 0) else 0.0
            realtime_factor = elapsed / audio_seconds if audio_seconds else 0.0
            log.info(
                "transcription_complete engine=%s model=%s audio_seconds=%.2f "
                "elapsed_seconds=%.2f realtime_factor=%.3f chunks=%d",
                getattr(engine, "id", "unknown"),
                model.id if model is not None else "unknown",
                audio_seconds,
                elapsed,
                realtime_factor,
                chunk_count,
            )
            self._record_usage(engine, model, audio)
            if preview and result.text:
                self.partialText.emit(result.text)
            self._workDone.emit(result.text, "", "")
        except Exception as exc:
            hint = getattr(exc, "hint", "")
            self._workDone.emit("", str(exc), hint)

    def _record_usage(self, engine: Any, model: CatalogModel | None, audio: Any) -> None:
        if self._tracker is None or not self._settings.usage_tracking_enabled_value():
            return
        try:
            usage = getattr(engine, "last_usage", None)
            if usage is not None:  # cloud: provider-reported numbers
                self._tracker.record(
                    usage.provider, usage.model, usage.audio_ms,
                    usage.tokens_in, usage.tokens_out, usage.cost_uusd,
                )
            else:
                model_id = model.id if model is not None else "unknown"
                audio_ms = int(audio.size / (TARGET_RATE / 1000))
                self._tracker.record("local", model_id, audio_ms=audio_ms)
        except Exception:
            pass  # stats must never break dictation

    # -- back on the GUI thread -------------------------------------------

    def _on_work_done(self, text: str, error: str, hint: str) -> None:
        if error:
            self._controller.fail()
            self.errorOccurred.emit(error, hint)
            if self._settings.soundCues:
                self._cues.play("error")
            return
        self._controller.reset()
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
        self._cues.shutdown()  # QtMultimedia must die before the app does


def _transcribe_with_long_form_chunks(
    engine: Any,
    audio: Any,
    language: str | None,
    on_segment: SegmentCallback | None = None,
    emit_preview: Callable[[bool], None] | None = None,
) -> tuple[TranscribeResult, int]:
    """Transcribe long local Whisper audio in bounded overlapping chunks.

    whisper.cpp and faster-whisper both become noticeably slower and more memory
    hungry on multi-minute inputs because they decode a growing context. Keeping
    chunks bounded gives predictable latency while preserving the existing path
    for short utterances and engines that manage chunking themselves.
    """
    if not _should_chunk(engine, audio):
        return engine.transcribe(audio, language=language, on_segment=on_segment), 1

    chunk_samples = LONG_FORM_CHUNK_SECONDS * TARGET_RATE
    overlap_samples = LONG_FORM_OVERLAP_SECONDS * TARGET_RATE
    stride_samples = chunk_samples - overlap_samples
    if stride_samples <= 0:
        return engine.transcribe(audio, language=language, on_segment=on_segment), 1

    accepted_segments: list[Segment] = []
    chunk_count = 0
    total_samples = int(audio.size)
    detected_language: str | None = None

    for start in range(0, total_samples, stride_samples):
        end = min(start + chunk_samples, total_samples)
        chunk = audio[start:end]
        if getattr(chunk, "size", 0) == 0:
            continue

        chunk_count += 1
        offset_ms = int(start * 1000 / TARGET_RATE)
        overlap_cutoff_ms = offset_ms + (LONG_FORM_OVERLAP_SECONDS * 1000 if start else 0)
        chunk_segments: list[Segment] = []

        def on_chunk_segment(
            segment: Segment,
            *,
            current_start: int = start,
            current_offset_ms: int = offset_ms,
            current_overlap_cutoff_ms: int = overlap_cutoff_ms,
            current_chunk_segments: list[Segment] = chunk_segments,
        ) -> None:
            adjusted = _offset_segment(segment, current_offset_ms)
            if current_start and _segment_midpoint(adjusted) < current_overlap_cutoff_ms:
                return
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
                if start and _segment_midpoint(adjusted) < overlap_cutoff_ms:
                    continue
                accepted_segments.append(adjusted)
                chunk_segments.append(adjusted)
        if emit_preview is not None and chunk_segments:
            emit_preview(True)
        if end >= total_samples:
            break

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


def _offset_segment(segment: Segment, offset_ms: int) -> Segment:
    return Segment(segment.text, segment.t0_ms + offset_ms, segment.t1_ms + offset_ms)


def _segment_midpoint(segment: Segment) -> float:
    return (segment.t0_ms + segment.t1_ms) / 2
