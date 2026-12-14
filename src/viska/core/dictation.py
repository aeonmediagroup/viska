"""The dictation pipeline: recorder → VAD/auto-stop → engine → text signals.

Owns the whole flow behind the record button, tray, CLI and D-Bus verbs.
Transcription runs on a worker thread; results come back to the GUI
thread through the _workDone signal. The engine stays loaded between
utterances and reloads only when the model or thread count changes.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from viska.core.appident import ActiveAppProbe, supported
from viska.core.appmodes import disables_proofreading, match_app_mode, style_prompt
from viska.core.audio import TARGET_RATE
from viska.core.engines.base import (
    EngineUnavailable,
    Segment,
    TranscribeResult,
    drop_edge_hallucinations,
    strip_non_speech,
)
from viska.core.engines.longform import (  # noqa: F401  (re-exported for tests/scripts)
    LONG_FORM_CHUNK_SECONDS,
    LONG_FORM_CUT_HOP_MS,
    LONG_FORM_CUT_SEARCH_SECONDS,
    LONG_FORM_CUT_WINDOW_MS,
    LONG_FORM_MIN_TAIL_SECONDS,
    LONG_FORM_THRESHOLD_SECONDS,
    _offset_segment,
    _plan_long_form_chunks,
    _should_chunk,
    _transcribe_with_long_form_chunks,
)
from viska.core.engines.manager import (
    EngineCancelled,
    EngineKey,
    EngineLease,
    EngineManager,
    LoadHandle,
    Priority,
    local_engine_key,
)
from viska.core.engines.remote import (
    PROMPT_NOT_SENT,
    REMOTE_HOST_ENGINE_ID,
    RemoteHostError,
)
from viska.core.filechooser import NativeAudioFileChooser
from viska.core.mediapause import MediaPause
from viska.core.models.catalog import Catalog, CatalogModel, load_catalog
from viska.core.models.registry import is_installed, models_dir, select_model
from viska.core.progressive import ProgressiveSegmenter, initial_prompt
from viska.core.runtimes import runtime_ready_for
from viska.core.selection import SelectionGrabber
from viska.core.settings import SettingsService
from viska.core.sounds import CuePlayer
from viska.core.startup import no_console_subprocess_kwargs as _no_console_subprocess_kwargs
from viska.core.state import AppController, AppState
from viska.core.textrules import command_language
from viska.core.translate import translation_prompt

if TYPE_CHECKING:
    from viska.core.languages import LanguageController

MIN_UTTERANCE_SECONDS = 0.3
PREVIEW_EMIT_INTERVAL_SECONDS = 0.25
# After the remote host failed, use the local model for this long before
# trying the host again (never one failed request per dictation).
REMOTE_HOST_BACKOFF_SECONDS = 60.0
# Failures that are not "the host is down": a backoff would hide them behind the local model.
# A changed certificate (pin_mismatch) must be reported on every attempt.
_NO_BACKOFF_KINDS = ("auth", "config", "pin_mismatch")
FFMPEG_EXPORT_TIMEOUT_SECONDS = 60
# Long films take a while: audio is decoded at many times real time, but not instantly.
FFMPEG_DECODE_TIMEOUT_SECONDS = 1800
# Progressive dictation transcribes most pieces while the user speaks; after stop the
# final job waits for that worker. A stuck engine must not leave the job waiting forever,
# so the wait is polled (cancel stays responsive) and bounded by a limit that grows with
# the recording: max(PROGRESSIVE_WAIT_MIN_SECONDS, factor x audio length).
PROGRESSIVE_WAIT_POLL_SECONDS = 0.25
PROGRESSIVE_WAIT_MIN_SECONDS = 120.0
PROGRESSIVE_WAIT_AUDIO_FACTOR = 3.0

Notifier = Callable[[str, str], None]
log = logging.getLogger("viska.dictation")

_MACOS_FFMPEG_PATHS = (
    Path("/opt/homebrew/bin/ffmpeg"),
    Path("/usr/local/bin/ffmpeg"),
    Path("/opt/local/bin/ffmpeg"),
)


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
    host_proofreads: bool = False
    host_owns_proofread: bool = False
    host_prompt: str = ""
    translate: bool = False
    started_at: float = 0.0  # time.monotonic() when the job was reserved
    # The dictation language that decides spoken commands, frozen when the recording
    # started ("" = unknown, so no commands; "auto" = the engine's reported language).
    command_language: str = ""


def host_proofreads_for_job(engine_id: str, where: str, proofread_auto: bool,
                            override: bool | None = None) -> bool:
    return (engine_id == REMOTE_HOST_ENGINE_ID and where == "host"
            and (proofread_auto if override is None else override))


# An in-flight job was invalidated, or the engine manager was shut down.
_JobCancelled = EngineCancelled


class _TranscriptionTimedOut(Exception):
    """The progressive worker did not finish within its time limit."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


def progressive_wait_limit(audio_seconds: float) -> float:
    """How long the final progressive job may wait for the worker, in seconds."""
    return max(PROGRESSIVE_WAIT_MIN_SECONDS, PROGRESSIVE_WAIT_AUDIO_FACTOR * audio_seconds)


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK))


def _resolve_ffmpeg() -> str | None:
    """Find FFmpeg in the frozen app's own bundle, PATH, or macOS package paths."""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root and sys.platform in ("win32", "darwin"):
        name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        bundled = Path(frozen_root) / "ffmpeg" / name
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
    finalTextForDelivery = Signal(str, bool, bool, str)  # text, live, skip proofread, command lang
    deliveryAborted = Signal(bool)  # came_from_live_recording
    noticeOccurred = Signal(str, str)  # non-fatal: message, detail (e.g. host fallback)
    levelChanged = Signal(float)
    errorOccurred = Signal(str, str)  # message, fix hint
    modelStatusChanged = Signal()
    latestRecordingChanged = Signal()
    preparingDelivery = Signal()  # capture an external macOS paste target
    recordingProofreadChoiceChanged = Signal()  # per-recording override armed/changed at start
    lastAppIdChanged = Signal(str)  # the app the latest recording started in
    canCancelTranscriptionChanged = Signal()

    _workDone = Signal(int, str, str, str, bool, str)  # job, text, error, hint, host, warning

    def __init__(
        self,
        controller: AppController,
        settings: SettingsService,
        tracker: Any = None,  # UsageTracker; writes only when the user opted in
        parent: QObject | None = None,
        engines: EngineManager | None = None,
        app_probe: ActiveAppProbe | None = None,
        prompt_language: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._settings = settings
        self._tracker = tracker
        self._cues = CuePlayer(self)
        self._media_pause = MediaPause()
        self._recorder: Any = None
        self._owns_engines = engines is None
        self._engines = engines if engines is not None else EngineManager()
        self._engines.set_idle_unload_seconds(settings.engine_idle_unload_minutes_value() * 60)
        self._gui_key: EngineKey | None = None
        self._remote_host_down_until = 0.0  # time.monotonic() deadline of the host backoff
        self._remote_host_last_error: Exception | None = None  # its hint explains a backoff
        self._remote_loopback = False  # the current stream goes to this machine's host service
        # A LocalHostDetector (host.local_service), set by the app: while a background
        # host service of this machine is healthy, "local" dictation uses it.
        self.local_host: Any = None
        self._recording_prewarm: LoadHandle | None = None
        self._progressive: ProgressiveSegmenter | None = None
        self._progressive_chunks: list[Any] = []
        self._progressive_worker: threading.Thread | None = None
        self._progressive_finished = threading.Event()
        self._progressive_finished.set()
        self._progressive_job: _TranscriptionJob | None = None
        self._progressive_lease: EngineLease | None = None
        self._progressive_parts: list[str] = []
        self._progressive_segments: list[Segment] = []
        self._progressive_lock = threading.Lock()
        self._progressive_error: Exception | None = None
        self._remote_stream: Any = None
        self._remote_frames: list[Any] = []
        self._remote_fed_samples = 0
        self._remote_recording = 0
        self._progressive_fed_samples = 0
        self._remote_thread: threading.Thread | None = None
        self._remote_lock = threading.Lock()
        self._remote_ready = threading.Event()
        self._progressive_prompt = ""
        self._progressive_reset = False
        self._progressive_trim_vad: Any = None
        self._vad: Any = None
        self._frames: Any = None
        self._autostop: Any = None
        self._worker: threading.Thread | None = None
        self._job_lock = threading.Lock()
        self._active_job: _TranscriptionJob | None = None
        self._next_job_id = 0
        self._can_cancel = False
        self._shutting_down = False
        self._level = 0.0
        self._last_recording: Any = None
        # None = follow the automatic-proofread switch; set at the start of a
        # recording by toggleAlternate(), and read back at delivery time.
        self._proofread_override: bool | None = None
        self._translate_recording = False
        self._command_selection = ""
        self._pending_command_request = 0
        self._early_command_result: tuple[int, str, str] | None = None
        self.selection_grabber = SelectionGrabber(self)
        self.selection_grabber.finished.connect(self._on_selection_grabbed)
        self._recording_host_proofreads = False
        self._recording_host_owns_proofread = False
        self._recording_engine_id = ""
        self._recording_host_prompt = ""
        # Spoken commands (punctuation, send word) follow the dictation language the
        # recording started with, never a setting changed while it is processed.
        self._recording_language = ""
        self._reported_languages: dict[int, str] = {}
        self._retargeted_jobs: set[int] = set()
        self._languages: LanguageController | None = None
        self.app_probe = app_probe if app_probe is not None else ActiveAppProbe(self)
        self._app_prompt_language = prompt_language or self._settings.proofread_prompt_language
        self.app_probe.detected.connect(self._on_app_detected)
        self._app_request_id = 0
        self._app_requesting = False
        self._early_app_result: tuple[int, str] | None = None
        self._recording_app = ""
        self._last_app_id = ""
        self._host_request_started = False
        self._recording_context_captured = False
        self._recording_epoch = 0
        self._audio_file_chooser = NativeAudioFileChooser(self)
        self.notifier: Notifier | None = None
        self._workDone.connect(self._on_work_done)
        controller.stateChanged.connect(lambda _state: self._refresh_can_cancel())
        settings.modelIdChanged.connect(self._on_local_engine_setting_changed)
        settings.engineChanged.connect(self._on_engine_setting_changed)
        settings.activeLanguageChanged.connect(self._on_local_engine_setting_changed)
        settings.languageModelsChanged.connect(self._on_local_engine_setting_changed)
        settings.sttDeviceChanged.connect(self._on_local_engine_setting_changed)
        settings.remoteHostUrlChanged.connect(self._on_remote_host_setting_changed)
        settings.remoteHostPinChanged.connect(self._on_remote_host_setting_changed)
        settings.engineIdleUnloadMinutesChanged.connect(
            lambda minutes: self._engines.set_idle_unload_seconds(minutes * 60)
        )

    def _on_engine_setting_changed(self, _engine_id: str) -> None:
        self._invalidate_engine()
        self.modelStatusChanged.emit()

    def _on_local_engine_setting_changed(self, *_args: object) -> None:
        """Discard a loaded/prewarming model when its local configuration changes."""
        self._invalidate_engine()
        self.modelStatusChanged.emit()

    def _on_remote_host_setting_changed(self, *_args: object) -> None:
        """A new host address/option: drop the old client and forget the backoff."""
        self._remote_host_down_until = 0.0
        self.remote_host_changed()

    def remote_host_changed(self) -> None:
        """Also called when the host token changes (it lives in the keyring)."""
        self._invalidate_engine()
        self.modelStatusChanged.emit()

    @property
    def _engine(self) -> Any:
        """The GUI's currently loaded engine, if any."""
        return self._engines.peek(self._gui_key)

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

    def model_for_language(self, language: str) -> CatalogModel | None:
        """The installed local model to transcribe ``language`` with, for jobs that pick
        their own language (meetings), independent of the dictation language.

        "" and "auto" follow ``current_model()`` when that is a Whisper model. Any other model
        (Cohere) cannot detect a language, so the best installed multilingual Whisper model is
        used instead. A named language uses its mapped model when that can serve it, else the
        best installed model that supports it. A model whose runtime is missing (Cohere) is
        never chosen.
        """
        directory = models_dir(self._settings.models_dir_value())
        catalog = load_catalog()
        preferred_id = cast(str, self._settings.modelId)

        if language in ("", "auto"):
            # Detecting the language needs a multilingual Whisper model: the current one when
            # it is, else the best installed one, and only then a one-language Whisper model.
            current = self.current_model()
            whisper_engines = ("fasterwhisper", "whispercpp")
            if (current is not None and current.engine in whisper_engines
                    and "multi" in current.languages):
                return current
            whisper = Catalog(
                models=tuple(
                    m for m in catalog.models
                    if m.engine in whisper_engines and "multi" in m.languages
                ),
                problems=(),
            )
            multilingual = select_model(whisper, directory, preferred_id=preferred_id,
                                        language_hint="auto")
            if multilingual is not None:
                return multilingual
            if current is not None and current.engine in whisper_engines:
                return current
            return None
        mapped_id = self._settings.language_model_for(language)
        if mapped_id:
            mapped = catalog.by_id(mapped_id)
            if (mapped is not None and mapped.supports_language(language)
                    and is_installed(mapped, directory)
                    and runtime_ready_for(mapped, directory)):
                return mapped
        candidates = Catalog(
            models=tuple(m for m in catalog.models if runtime_ready_for(m, directory)),
            problems=())
        return select_model(candidates, directory, preferred_id=preferred_id,
                            language_hint=language, require_language=True)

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
        if engine_id == REMOTE_HOST_ENGINE_ID:
            return self._remote_host_label()
        if engine_id != "local":
            from viska.core.engines.cloud import CLOUD_ENGINES

            cls = CLOUD_ENGINES.get(engine_id)
            return f"{cls.name} — {cls.default_model}" if cls else ""
        model = self.current_model()
        return model.name if model is not None else ""

    def _remote_host_label(self) -> str:
        from urllib.parse import urlsplit

        host = urlsplit(self._settings.remote_host_url_value()).hostname or ""
        label = self.tr("Remote GPU (Viska host)")
        return f"{label} — {host}" if host else label

    def _get_is_cloud(self) -> bool:
        return self._settings.engine_value() not in ("local", REMOTE_HOST_ENGINE_ID)

    def _get_is_remote_host(self) -> bool:
        return self._settings.engine_value() == REMOTE_HOST_ENGINE_ID

    modelName = Property(str, _get_model_name, notify=modelStatusChanged)
    isCloud = Property(bool, _get_is_cloud, notify=modelStatusChanged)
    isRemoteHost = Property(bool, _get_is_remote_host, notify=modelStatusChanged)

    def diagnostics_status(self) -> tuple[str, str]:
        """Return an allowlisted engine identity/status without error details."""
        engine_id = self._settings.engine_value()
        loaded = self._engine is not None
        loading = self._engines.is_loading()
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

    def translate_for_recording(self) -> bool:
        return self._translate_recording

    def command_for_recording(self) -> str:
        return self._command_selection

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
    recordingTranslates = Property(
        bool, translate_for_recording, notify=recordingProofreadChoiceChanged
    )
    recordingCommands = Property(
        bool, lambda self: bool(self._command_selection),
        notify=recordingProofreadChoiceChanged,
    )

    lastAppId = Property(str, lambda self: self._last_app_id, notify=lastAppIdChanged)
    appModesSupported = Property(bool, lambda self: supported(), constant=True)

    def set_app_prompt_language(self, language: Callable[[], str]) -> None:
        """Use the proofreader's prompt language for per-app host prompts."""
        self._app_prompt_language = language

    def app_for_recording(self) -> str:
        return self._recording_app

    def _on_app_detected(self, request_id: int, app_id: str) -> None:
        if self._app_requesting:
            self._early_app_result = (request_id, app_id)
            return
        if request_id != self._app_request_id or self._recording_context_captured:
            return
        self._recording_app = app_id
        if app_id and self._last_app_id != app_id:
            self._last_app_id = app_id
            self.lastAppIdChanged.emit(app_id)
        if self._translate_recording or self._command_selection:
            return
        mode = match_app_mode(self._settings.app_modes_value(), app_id)
        if mode is None:
            return
        with self._remote_lock:
            if self._host_request_started:
                return
            if disables_proofreading(mode):
                self._recording_host_proofreads = False
            else:
                prompt = style_prompt(mode, self._settings.proofread_level_value(),
                                      self._settings.proofread_custom_prompt_value(),
                                      self._app_prompt_language())
                if prompt is not None:
                    self._recording_host_prompt = prompt

    @Slot()
    def refreshModelStatus(self) -> None:
        self.modelStatusChanged.emit()

    def _begin_job(
        self, is_live_recording: bool, engine_id: str, model: CatalogModel | None,
        language_override: str = "",
    ) -> _TranscriptionJob | None:
        """Snapshot dispatch settings and reserve the single worker slot.

        ``language_override`` ("" = the dictation language) lets a file import name the
        language of its own audio without touching the user's dictation language.
        """
        with self._job_lock:
            if self._shutting_down or self._active_job is not None:
                return None
            self._next_job_id += 1
            self._reported_languages.clear()
            self._retargeted_jobs.clear()
            language = language_override or self.transcription_language()
            job = _TranscriptionJob(
                id=self._next_job_id,
                is_live_recording=is_live_recording,
                engine_id=engine_id,
                model=model,
                model_directory=models_dir(self._settings.models_dir_value()),
                threads=self._settings.stt_threads_value(),
                device=self._settings.stt_device_value(),
                language=language,
                preview=self._settings.transcription_mode_value() == "streaming",
                vad_enabled=bool(self._settings.vadEnabled),
                filter_subtitle_phrases=bool(self._settings.filterSubtitlePhrases),
                host_proofreads=(
                    self._recording_host_proofreads if is_live_recording else
                    host_proofreads_for_job(
                        engine_id, self._settings.remote_proofread_where_value(),
                        self._settings.proofread_auto_value(),
                    )
                ),
                host_owns_proofread=(
                    self._recording_host_owns_proofread if is_live_recording else
                    engine_id == REMOTE_HOST_ENGINE_ID and
                    self._settings.remote_proofread_where_value() == "host"
                ),
                host_prompt=(self._recording_host_prompt if is_live_recording
                             else self._host_proofread_prompt()),
                translate=self._translate_recording if is_live_recording else False,
                started_at=time.monotonic(),
                # A recording switched to another language after it started is
                # ambiguous, so it gets no commands; a file import has no start.
                command_language=(
                    (self._recording_language if self._recording_language == language else "")
                    if is_live_recording else language
                ),
            )
            self._active_job = job
            return job

    def _job_model(self, engine_id: str, language: str = "") -> CatalogModel | None:
        """The local model a job needs: the engine itself, or the host's fallback.

        ``language`` "" follows the dictation language; a code picks the model for that
        language instead, as meetings do.
        """
        if engine_id == "local" or (
            engine_id == REMOTE_HOST_ENGINE_ID
            and self._settings.remote_host_fallback_local_value()
        ):
            return self.model_for_language(language) if language else self.current_model()
        return None

    def _has_active_job(self) -> bool:
        with self._job_lock:
            return self._shutting_down or self._active_job is not None

    def _is_active_job(self, job: _TranscriptionJob) -> bool:
        with self._job_lock:
            return (not self._shutting_down and self._active_job is not None
                    and self._active_job.id == job.id)

    @staticmethod
    def _uses_edge_vad(job: _TranscriptionJob) -> bool:
        if not (job.is_live_recording and job.vad_enabled):
            return False
        if job.engine_id != "local":
            # Cloud STT: trimming silent edges also shortens the paid upload.
            return True
        return job.model is not None and job.model.engine in (
            "whispercpp", "fasterwhisper", "cohere"
        )

    def _progressive_speech(self, audio: Any, job: _TranscriptionJob) -> Any | None:
        """Trim the outer silence of one progressive piece; None if it holds no speech.

        Pieces end inside a pause and the last one usually ends in the silence
        before the stop key. With the earlier text as prompt, Whisper fills such
        silence with invented outro lines, so it never reaches the model.
        """
        if not self._uses_edge_vad(job):
            return audio
        from viska.core.vad import create_silero_vad, trim_silence_edges

        if self._progressive_trim_vad is None:
            self._progressive_trim_vad = create_silero_vad()
        trimmed, detector = trim_silence_edges(audio, self._progressive_trim_vad)
        log.info(
            "progressive_vad_trimmed original_seconds=%.2f retained_seconds=%.2f detector=%s",
            audio.size / TARGET_RATE,
            trimmed.size / TARGET_RATE if trimmed is not None else 0.0,
            detector,
        )
        return trimmed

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
    def toggleTranslate(self) -> None:
        if self._controller.app_state is AppState.LISTENING:
            self.stopListening()
        else:
            self._start_listening(None, translate=True)

    @Slot()
    def toggleCommand(self) -> None:
        if self._controller.app_state is AppState.LISTENING:
            self.stopListening()
        elif not self._pending_command_request and not self._has_active_job():
            self._pending_command_request = -1
            self._early_command_result = None
            try:
                self._pending_command_request = self.selection_grabber.request()
            except Exception:
                self._pending_command_request = 0
                self._selection_error("unsupported")
                return
            if self._early_command_result is not None:
                self._on_selection_grabbed(*self._early_command_result)
                self._early_command_result = None

    def _selection_error(self, code: str) -> None:
        if code == "empty":
            self.errorOccurred.emit(
                self.tr("No text was selected"),
                self.tr("Select the text you want to change, then press the shortcut again."),
            )
        elif code == "self":
            self.errorOccurred.emit(
                self.tr("Select text in another app"),
                self.tr("Rewrite selection works on text in other apps."),
            )
        else:
            self.errorOccurred.emit(
                self.tr("Viska could not read the selected text"),
                self.tr("Install wl-clipboard (wl-paste) to rewrite selected text. "
                        "GNOME on Wayland does not allow it.")
                if os.environ.get("WAYLAND_DISPLAY") else
                self.tr("Allow Viska under System Settings → Privacy & Security → "
                        "Accessibility, then try again.")
                if sys.platform == "darwin" else
                self.tr("Keep the text selected and try again."),
            )

    def _on_selection_grabbed(self, request_id: int, text: str, error: str) -> None:
        if self._pending_command_request == -1:
            self._early_command_result = (request_id, text, error)
            return
        if request_id != self._pending_command_request:
            return
        self._pending_command_request = 0
        if error or not text:
            self._selection_error(error or "empty")
            return
        if self._has_active_job() or self._controller.app_state in (
            AppState.LISTENING, AppState.TRANSCRIBING
        ):
            return
        self._start_listening(None, command=True, command_selection=text)

    @Slot()
    def startListening(self) -> None:
        self._start_listening(None)

    def _start_listening(self, proofread_override: bool | None, translate: bool = False,
                         command: bool = False, command_selection: str = "") -> None:
        if self._has_active_job() or self._controller.app_state in (
            AppState.LISTENING,
            AppState.TRANSCRIBING,
        ):
            return
        self._proofread_override = proofread_override
        self._translate_recording = translate
        self._command_selection = command_selection if command else ""
        self._pending_command_request = 0
        self._recording_epoch += 1
        self._recording_app = ""
        self._host_request_started = False
        self._recording_context_captured = False
        self._app_request_id = 0
        self._early_app_result = None
        self._recording_engine_id = self._settings.engine_value()
        self._recording_language = self.transcription_language()
        self._recording_host_proofreads = (
            not command and host_proofreads_for_job(
                self._settings.engine_value(), self._settings.remote_proofread_where_value(),
                self._settings.proofread_auto_value(), True if translate else proofread_override,
            )
        )
        self._recording_host_owns_proofread = (
            not command and self._settings.engine_value() == REMOTE_HOST_ENGINE_ID
            and self._settings.remote_proofread_where_value() == "host"
        )
        self._recording_host_prompt = (
            "" if command else (
                translation_prompt(self._settings.translate_to_value())
                if translate and self._recording_host_proofreads else self._host_proofread_prompt()
            )
        )
        self._app_requesting = True
        try:
            self._app_request_id = self.app_probe.request()
        except Exception:
            self._app_request_id = 0
        finally:
            self._app_requesting = False
        if self._early_app_result is not None:
            self._on_app_detected(*self._early_app_result)
            self._early_app_result = None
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
        if self._settings.pause_media_value():
            self._media_pause.pause()
        log.info("capture_started")
        # Transcribe while speaking through a host: the Remote GPU, or this machine's own
        # background host service, to which local dictation is routed (loopback). Without
        # the second case, a workstation running the host service never transcribed while
        # the user was speaking.
        loopback_stream = (self._settings.progressive_transcription_value()
                           and self._recording_engine_id == "local" and model is not None
                           and model.engine in ("fasterwhisper", "whispercpp")
                           and bool(self._local_host_likely(model)))
        self._remote_loopback = loopback_stream
        if (self._settings.progressive_transcription_value()
                and self._recording_engine_id == REMOTE_HOST_ENGINE_ID
                and not self._remote_host_backed_off()) or loopback_stream:
            with self._remote_lock:
                self._remote_recording += 1
                self._remote_frames.clear()
                self._remote_fed_samples = 0
            self._remote_ready.clear()
            epoch = self._recording_epoch
            self._remote_thread = threading.Thread(target=self._start_remote_stream,
                                                   args=(epoch, loopback_stream), daemon=True)
            self._remote_thread.start()
        # Loading a local model can take several seconds for medium/large
        # variants. Do it only after audio capture is live, on a worker, so
        # the record button and first samples are never delayed by model I/O.
        self._recording_prewarm = (
            self._prewarm_local_engine(model)
            if model is not None and not self._local_host_likely(model)
            else None
        )
        if (self._settings.progressive_transcription_value() and model is not None
                and model.engine in ("fasterwhisper", "whispercpp")
                and not self._local_host_likely(model)):
            progressive_job = self._begin_job(True, "local", model)
            if progressive_job is not None:
                self._progressive_job = progressive_job
                self._progressive = ProgressiveSegmenter()
                self._progressive_fed_samples = 0
                self._progressive_parts.clear()
                self._progressive_segments.clear()
                self._progressive_prompt = ""
                self._progressive_reset = False
                self._progressive_error = None
                self._progressive_lease = None
                self._progressive_finished.set()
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
        if self._controller.app_state is AppState.LISTENING and self._remote_thread is not None:
            with self._remote_lock:
                self._remote_frames.append(block.copy())
        if self._controller.app_state is AppState.LISTENING and self._progressive is not None:
            self._feed_progressive(block)
            self._start_progressive_worker()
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

    def _feed_progressive(self, block: Any) -> None:
        if self._progressive is None:
            return
        for cut in self._progressive.feed(block):
            with self._progressive_lock:
                self._progressive_chunks.append(cut)
        self._progressive_fed_samples += len(block)

    def _start_remote_stream(self, epoch: int | None = None, loopback: bool = False) -> None:
        engine = None
        stream = None
        with self._remote_lock:
            recording = self._remote_recording
        try:
            if loopback:
                target = self.local_host.target()
                if target is None:
                    return  # no host service after all: stop transcribes locally
                engine = self._new_remote_host_engine(target)
            else:
                engine = self._new_remote_host_engine()
            with self._remote_lock:
                # This machine's host service never proofreads; the local pipeline does.
                proofread = False if loopback else self._recording_host_proofreads
                prompt = None if loopback else self._recording_host_prompt
                if epoch is None or epoch == self._recording_epoch:
                    self._host_request_started = True
            stream = engine.open_stream(
                lambda text: self.partialText.emit(text)
                if self._controller.app_state is AppState.LISTENING else None,
                self.transcription_language(),
                proofread=proofread,
                prompt=prompt,
            )
            if stream is None:
                return
            with self._remote_lock:
                valid = (self._remote_recording == recording
                         and self._remote_thread is threading.current_thread()
                         and self._controller.app_state in (
                             AppState.LISTENING, AppState.TRANSCRIBING))
                if valid:
                    self._remote_stream = stream
            if not valid:
                stream.cancel()
                return
            self._remote_ready.set()
            while (self._controller.app_state is AppState.LISTENING
                   and self._remote_stream is stream):
                with self._remote_lock:
                    frames, self._remote_frames = self._remote_frames, []
                for frame in frames:
                    stream.feed(frame)
                    with self._remote_lock:
                        self._remote_fed_samples += len(frame)
                stream.poll()
                time.sleep(.04)
        except Exception as exc:
            # The ordinary POST path remains the fallback if the stream fails.
            with self._remote_lock:
                if self._remote_recording == recording:
                    if loopback:
                        self.local_host.mark_failed()
                    elif stream is None and (
                        getattr(exc, "kind", "error") not in _NO_BACKOFF_KINDS
                    ):
                        # Only a host that could not be reached at all is backed off. A stream
                        # that broke after it opened leaves the host to the HTTP POST reserve,
                        # and _fallback_to_local backs off if that fails too.
                        self._remote_host_last_error = exc
                        self._remote_host_down_until = (
                            time.monotonic() + REMOTE_HOST_BACKOFF_SECONDS
                        )
                    if self._remote_stream is stream:
                        self._remote_stream = None
            if stream is not None:
                with contextlib.suppress(Exception):
                    stream.cancel()
        finally:
            self._remote_ready.set()
            if engine is not None:
                engine.unload()

    def _start_progressive_worker(self) -> None:
        worker = self._progressive_worker
        if (self._progressive_job is None or not self._progressive_chunks
                or worker is not None and worker.is_alive()):
            return
        self._progressive_finished.clear()
        self._progressive_worker = threading.Thread(target=self._process_progressive,
                                                    daemon=True)
        self._progressive_worker.start()

    def _process_progressive(self) -> None:
        job = self._progressive_job
        if job is None or job.model is None:
            self._progressive_finished.set()
            return
        try:
            if self._progressive_lease is None:
                lease = self._acquire_local_engine(
                    job.model, self._recording_prewarm, threads=job.threads,
                    device=job.device, directory=job.model_directory,
                    cancelled=lambda: not self._is_active_job(job),
                )
                if not self._is_active_job(job):
                    # Cancelled or timed out while the model loaded: nobody else will
                    # release this lease, and it must not leak into a newer recording.
                    lease.release()
                    return
                self._progressive_lease = lease
            while True:
                if not self._is_active_job(job):
                    break
                with self._progressive_lock:
                    if not self._progressive_chunks:
                        break
                    cut = self._progressive_chunks.pop(0)
                speech = self._progressive_speech(cut.audio, job)
                if speech is None:
                    self._progressive_reset = cut.reset_prompt
                    continue
                engine = self._progressive_lease.engine
                with self._progressive_lease.inference(
                        cancelled=lambda: not self._is_active_job(job)):
                    if engine.id in ("fasterwhisper", "whispercpp"):
                        context = initial_prompt(self._progressive_prompt, self._progressive_reset)
                        vocabulary = ", ".join(self._settings.vocabulary_value())[:600]
                        engine.initial_prompt = ", ".join(filter(None, (vocabulary, context)))[:600]
                    result = engine.transcribe(speech, language=job.language)
                if not self._is_active_job(job):
                    break
                self._note_reported_language(job, result.language)
                self._progressive_parts.append(result.text)
                self._progressive_segments.extend(result.segments)
                self._progressive_prompt = " ".join(self._progressive_parts)
                if self._progressive is not None:
                    self._progressive.set_previous_text(self._progressive_prompt)
                self._progressive_reset = cut.reset_prompt
                self.partialText.emit(self._progressive_prompt)
        except Exception as exc:
            self._progressive_error = exc
        finally:
            self._progressive_finished.set()

    def _on_recorder_error(self, message: str) -> None:
        self._media_pause.resume()
        self._cancel_progressive()
        if self._remote_stream is not None:
            self._remote_stream.cancel()
            self._remote_stream = None
        self._controller.fail()
        self.errorOccurred.emit(message, "")
        if self._settings.soundCues:
            self._cues.play("error")

    @Slot()
    def cancel(self) -> None:
        """Discard the current recording without transcribing or delivering it."""
        if self._controller.app_state is not AppState.LISTENING:
            return
        self._media_pause.resume()
        self._cancel_progressive()
        if self._remote_stream is not None:
            self._remote_stream.cancel()
            self._remote_stream = None
        if self._recorder is not None:
            self._recorder.stop()
        self._recording_prewarm = None
        self._controller.reset()

    def _get_can_cancel(self) -> bool:
        with self._job_lock:
            running = not self._shutting_down and self._active_job is not None
        return running and self._controller.app_state is AppState.TRANSCRIBING

    def _refresh_can_cancel(self) -> None:
        value = self._get_can_cancel()
        if value != self._can_cancel:
            self._can_cancel = value
            self.canCancelTranscriptionChanged.emit()

    canCancelTranscription = Property(bool, _get_can_cancel, notify=canCancelTranscriptionChanged)

    @Slot()
    def cancelTranscription(self) -> None:
        """Abandon the transcription in flight; nothing is delivered, no error is shown.

        Dropping the active job is the cancel flag: every worker check goes through
        ``_is_active_job``, a job never becomes active again (ids only grow), and a late
        ``_workDone`` is ignored because it no longer matches the active job. A request
        already posted to a host cannot be recalled; its result is simply discarded.
        """
        if self._controller.app_state is not AppState.TRANSCRIBING:
            return
        with self._job_lock:
            job = self._active_job
            if self._shutting_down or job is None:
                return
            self._active_job = None
        log.info(
            "transcription_cancelled job=%d seconds_done=%.1f",
            job.id, max(0.0, time.monotonic() - job.started_at),
        )
        self._controller.reset()
        self._refresh_can_cancel()
        self.deliveryAborted.emit(job.is_live_recording)  # release the captured paste target

    @Slot()
    def stopListening(self) -> None:
        if self._controller.app_state is not AppState.LISTENING:
            return
        utterance = self._recorder.stop()
        self._media_pause.resume()
        if self._progressive is not None and self._progressive_fed_samples < len(utterance):
            self._feed_progressive(utterance[self._progressive_fed_samples:])
        log.info("capture_stopped audio_seconds=%.2f", utterance.size / TARGET_RATE)
        if self._settings.soundCues:
            self._cues.play("stop")
        if utterance.size < MIN_UTTERANCE_SECONDS * 16_000:
            self._cancel_progressive()
            if self._remote_stream is not None:
                self._remote_stream.cancel()
                self._remote_stream = None
            self._controller.reset()  # too short to mean anything
            if self._command_selection:
                self.errorOccurred.emit(self.tr("Rewrite failed; nothing was changed."), "")
            return
        self._last_recording = utterance.copy()
        self.latestRecordingChanged.emit()
        engine_id = self._recording_engine_id
        model = self._job_model(engine_id)
        prewarm = self._recording_prewarm
        self._recording_prewarm = None
        if engine_id == "local" and model is None:
            self._controller.reset()
            return
        job = self._progressive_job or self._begin_job(True, engine_id, model)
        if job is None:
            self._controller.reset()
            return
        self._recording_context_captured = True
        self._host_request_started = True
        self.preparingDelivery.emit()
        self._controller.startTranscribing()
        target = (self._transcribe_progressive if self._progressive_job is not None
                  else self._transcribe_remote_stream if self._remote_thread is not None
                  else self._transcribe)
        self._worker = threading.Thread(
            target=target, args=(utterance, job, prewarm), daemon=True
        )
        self._worker.start()

    def _transcribe_remote_stream(self, audio: Any, job: _TranscriptionJob,
                                  prewarm: LoadHandle | None = None) -> None:
        loopback = self._remote_loopback
        if not loopback and self._remote_host_backed_off():
            with self._remote_lock:
                self._remote_recording += 1
                self._remote_stream = None
                self._remote_thread = None
            self._transcribe(audio, job, prewarm)
            return
        self._remote_ready.wait(timeout=3)
        with self._remote_lock:
            stream = self._remote_stream
            if stream is None:
                self._remote_recording += 1
                self._remote_thread = None
        if stream is None:
            self._transcribe(audio, job, prewarm)
            return
        try:
            if self._remote_thread is not None:
                self._remote_thread.join(timeout=3)
            with self._remote_lock:
                frames, self._remote_frames = self._remote_frames, []
                fed = self._remote_fed_samples
            for frame in frames:
                stream.feed(frame)
                fed += len(frame)
            if fed < len(audio):
                stream.feed(audio[fed:])
            text = stream.finish(self.transcription_language())
            if self._is_active_job(job):
                self._workDone.emit(job.id, text, "", "", True,
                                    getattr(getattr(stream, "engine", None),
                                            "last_proofread_warning", None) or "")
        except Exception:
            if loopback:
                self.local_host.mark_failed()  # the local model takes this one
            # No backoff here: it would make _transcribe skip the host, so the HTTP POST
            # reserve would never be tried. _fallback_to_local backs off if the POST fails too.
            if self._is_active_job(job):
                self._transcribe(audio, job, prewarm)  # POST/fallback to local
        finally:
            with self._remote_lock:
                self._remote_recording += 1
                if self._remote_stream is stream:
                    self._remote_stream = None
                self._remote_thread = None

    def _cancel_progressive(self) -> None:
        with self._job_lock:
            if self._active_job is self._progressive_job:
                self._active_job = None
        self._progressive_job = None
        self._progressive = None
        with self._progressive_lock:
            self._progressive_chunks.clear()
        # A running inference is allowed to finish; it cannot publish after cancellation.

    def _await_progressive_worker(self, job: _TranscriptionJob, audio_seconds: float,
                                  started: float, limit: float) -> bool:
        """Wait for the progressive worker in short steps; False if the job was dropped.

        Raises _TranscriptionTimedOut when the worker is still busy after ``limit``
        seconds (counted from ``started``). The worker itself is never interrupted:
        a cancelled or timed-out inference may keep running, it just cannot publish.
        """
        while True:
            worker = self._progressive_worker
            if self._progressive_finished.is_set() and (worker is None or not worker.is_alive()):
                return True
            if not self._is_active_job(job):
                return False
            waited = time.monotonic() - started
            if waited >= limit:
                with self._progressive_lock:
                    pending = len(self._progressive_chunks)
                log.warning(
                    "progressive_wait_timeout job=%d audio_seconds=%.2f waited_seconds=%.1f "
                    "limit_seconds=%.1f pending_pieces=%d worker_alive=%s",
                    job.id, audio_seconds, waited, limit, pending,
                    worker is not None and worker.is_alive(),
                )
                raise _TranscriptionTimedOut(
                    self.tr("Transcription timed out"),
                    self.tr("Transcription did not finish in time; "
                            "the recording is kept so you can try again."),
                )
            step = min(PROGRESSIVE_WAIT_POLL_SECONDS, max(0.0, limit - waited))
            if not self._progressive_finished.is_set():
                self._progressive_finished.wait(step)
            elif worker is not None:
                worker.join(step)

    @staticmethod
    def _release_progressive_lease(lease: EngineLease) -> None:
        if lease.engine.id in ("fasterwhisper", "whispercpp"):
            lease.engine.initial_prompt = ""
        lease.release()

    def _transcribe_progressive(self, audio: Any, job: _TranscriptionJob,
                                prewarm: LoadHandle | None = None) -> None:
        audio_seconds = getattr(audio, "size", 0) / TARGET_RATE
        wait_started = time.monotonic()
        wait_limit = progressive_wait_limit(audio_seconds)
        try:
            if not self._await_progressive_worker(job, audio_seconds, wait_started, wait_limit):
                return
            with self._progressive_lock:
                has_cuts = bool(self._progressive_chunks)
            if has_cuts and self._progressive_error is None:
                # The pieces cut at stop run on the worker too, so the same limit applies.
                self._start_progressive_worker()
                if not self._await_progressive_worker(job, audio_seconds, wait_started,
                                                      wait_limit):
                    return
            if self._progressive_error is not None:
                raise self._progressive_error
            if self.transcription_language() != job.language:
                self._retargeted_jobs.add(job.id)
                self._progressive_parts.clear()
                self._progressive_segments.clear()
                self._progressive = None
                if self._progressive_lease is not None:
                    if self._progressive_lease.engine.id in ("fasterwhisper", "whispercpp"):
                        self._progressive_lease.engine.initial_prompt = ""
                    self._progressive_lease.release()
                    self._progressive_lease = None
                updated_model = self.current_model()
                self._transcribe(audio, replace(job, language=self.transcription_language(),
                                                model=updated_model or job.model), prewarm)
                return
            segmenter = self._progressive
            if segmenter is None:
                return
            stopped = time.perf_counter()
            tail = segmenter.tail()
            if len(tail):
                speech = self._progressive_speech(tail, job)
                tail = tail[:0] if speech is None else speech
            if self._progressive_lease is None:
                assert job.model is not None
                self._progressive_lease = self._acquire_local_engine(
                    job.model, prewarm, threads=job.threads, device=job.device,
                    directory=job.model_directory,
                    cancelled=lambda: not self._is_active_job(job),
                )
            inference_seconds = 0.0
            if len(tail) and self._is_active_job(job):
                engine = self._progressive_lease.engine
                earlier = self._progressive_prompt
                heard: list[str] = []

                def preview(segment: Segment) -> None:
                    # The pieces before the tail are already shown; extend them.
                    heard.append(segment.text)
                    if self._is_active_job(job):
                        self.partialText.emit(
                            strip_non_speech(" ".join(filter(None, (earlier, *heard)))))

                inference_started = time.perf_counter()
                with self._progressive_lease.inference(
                        cancelled=lambda: not self._is_active_job(job)):
                    if engine.id in ("fasterwhisper", "whispercpp"):
                        context = initial_prompt(self._progressive_prompt, self._progressive_reset)
                        vocabulary = ", ".join(self._settings.vocabulary_value())[:600]
                        engine.initial_prompt = ", ".join(filter(None, (vocabulary, context)))[:600]
                    result = engine.transcribe(tail, language=job.language,
                                               on_segment=preview if job.preview else None)
                inference_seconds = time.perf_counter() - inference_started
                self._note_reported_language(job, result.language)
                self._progressive_parts.append(result.text)
                self._progressive_segments.extend(result.segments)
            segments = self._progressive_segments
            if job.filter_subtitle_phrases:
                segments = drop_edge_hallucinations(segments)
            text = " ".join(part.strip() for part in self._progressive_parts if part.strip())
            if job.filter_subtitle_phrases and segments != self._progressive_segments:
                text = TranscribeResult(segments=segments).text
            if self._is_active_job(job):
                lease = self._progressive_lease
                log.info(
                    "transcription_complete engine=%s mode=progressive model=%s "
                    "audio_seconds=%.2f model_load_seconds=%.2f inference_seconds=%.2f "
                    "pipeline_seconds=%.2f tail_seconds=%.2f",
                    getattr(lease.engine, "id", "unknown"),
                    job.model.id if job.model is not None else "unknown",
                    getattr(audio, "size", 0) / TARGET_RATE,
                    lease.load_seconds,
                    inference_seconds,
                    time.perf_counter() - stopped,
                    len(tail) / TARGET_RATE,
                )
                if job.preview and text:
                    self.partialText.emit(strip_non_speech(text))
                self._record_usage(lease.engine, job.model, audio)
                self._workDone.emit(job.id, strip_non_speech(text), "", "", False, "")
        except Exception as exc:
            if self._is_active_job(job):
                if isinstance(exc, _TranscriptionTimedOut) and self._last_recording is None:
                    # Normally stopListening kept it already; Save latest recording uses it.
                    self._last_recording = audio.copy()
                    self.latestRecordingChanged.emit()
                self._workDone.emit(job.id, "", str(exc), getattr(exc, "hint", ""), False, "")
        finally:
            held = self._progressive_lease
            worker = self._progressive_worker
            if held is not None:
                if worker is not None and worker.is_alive():
                    # A timed-out or cancelled worker may still be inside the engine:
                    # it keeps its lease until it returns, however long that takes.
                    def release_when_done(
                        worker: threading.Thread = worker, held: EngineLease = held,
                    ) -> None:
                        worker.join()
                        self._release_progressive_lease(held)

                    threading.Thread(target=release_when_done, daemon=True).start()
                else:
                    self._release_progressive_lease(held)
            self._progressive_lease = None
            self._progressive = None
            self._progressive_job = None
            self._progressive_worker = None
            self._progressive_parts.clear()
            self._progressive_segments.clear()
            self._progressive_prompt = ""
            self._progressive_error = None

    def set_languages(self, languages: LanguageController) -> None:
        """Share the language list the import picker offers (the same one meetings use)."""
        self._languages = languages

    @Slot(result="QVariantList")
    def importLanguageOptions(self) -> list[dict[str, str]]:
        """Languages for the file-import picker as ``[{code, label}]``.

        The first row is ``{"code": "", ...}`` ("Same as dictation (<active language>)");
        the rest are the languages Viska can serve now, as in the meeting picker.
        """
        from viska.core.languages import LANGUAGE_NAMES

        active = self.transcription_language()
        name = LANGUAGE_NAMES.get(active, active.upper())
        options = [{"code": "",
                    "label": self.tr("Same as dictation (%1)").replace("%1", name)}]
        if self._languages is not None:
            options += [
                {"code": str(option["code"]), "label": str(option["name"])}
                for option in cast("list[dict[str, object]]", self._languages.options)
                if option["available"]
            ]
        return options

    @Slot(str, result=bool)
    def transcribeAudioFile(self, source: str) -> bool:
        return self._import_audio_file(source, "")

    @Slot(str, str, result=bool)
    def transcribeAudioFileIn(self, source: str, language: str) -> bool:
        """Transcribe a file in ``language`` ("" = the dictation language).

        The dictation language the user has chosen is left alone.
        """
        return self._import_audio_file(source, language.strip())

    def _import_audio_file(self, source: str, language: str) -> bool:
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
                self.tr("File not found"),
                self.tr("Choose an existing audio or video file."),
            )
            return False
        from viska.core.languages import LANGUAGE_NAMES

        if language and language not in LANGUAGE_NAMES:
            self.errorOccurred.emit(
                self.tr("Unknown language"),
                self.tr("Choose one of the languages in the list."),
            )
            return False
        engine_id = self._settings.engine_value()
        model = self._job_model(engine_id, language)
        if engine_id == "local" and model is None:
            self._controller.fail()
            if language:
                self.errorOccurred.emit(
                    self.tr("No speech model installed for %1").replace(
                        "%1", LANGUAGE_NAMES[language]),
                    self.tr("Download a model for this language or choose another language."),
                )
            else:
                self.errorOccurred.emit(
                    self.tr("No speech model installed"),
                    self.tr("Run the setup guide or download a model first."),
                )
            return False
        job = self._begin_job(False, engine_id, model, language)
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

    def _reject_if_busy(self) -> bool:
        if self._has_active_job() or self._controller.app_state in (
            AppState.LISTENING,
            AppState.TRANSCRIBING,
        ):
            self.errorOccurred.emit(
                self.tr("Viska is busy"),
                self.tr("Stop the current recording or wait for transcription to finish."),
            )
            return True
        return False

    @Slot(str, str, result=bool)
    def chooseAudioFileForTranscription(self, folder: str, title: str) -> bool:
        if self._reject_if_busy():
            return False
        selected = self._audio_file_chooser.open(title, folder)
        return bool(selected and self.transcribeAudioFile(selected))

    @Slot(str, str, result=str)
    def chooseAudioFile(self, folder: str, title: str) -> str:
        """Let the user pick an audio file without starting anything.

        The import dialog uses this so the user can decide afterwards whether
        the file becomes dictated text or a meeting transcript.
        """
        if self._reject_if_busy():
            return ""
        return self._audio_file_chooser.open(title, folder) or ""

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

    def _decode_audio_file(self, path: Path, cancelled: Callable[[], bool] | None = None) -> Any:
        ffmpeg = _resolve_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError(self.tr("FFmpeg is required to import audio and video files."))
        try:
            command = [
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(path.resolve()),
                "-vn",  # decode the sound only: films carry video, subtitles and data streams
                "-sn",
                "-dn",
                "-f",
                "f32le",
                "-acodec",
                "pcm_f32le",
                "-ac",
                "1",
                "-ar",
                "16000",
                "pipe:1",
            ]
            if cancelled is None:
                proc = subprocess.run(
                    command,
                    check=False,
                    capture_output=True,
                    timeout=FFMPEG_DECODE_TIMEOUT_SECONDS,
                    **_no_console_subprocess_kwargs(),
                )
            else:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    **_no_console_subprocess_kwargs(),
                )
                try:
                    deadline = time.monotonic() + FFMPEG_DECODE_TIMEOUT_SECONDS
                    while True:
                        if cancelled():
                            process.kill()
                            process.communicate()
                            raise _JobCancelled
                        try:
                            stdout, stderr = process.communicate(
                                timeout=min(1, max(0.01, deadline - time.monotonic()))
                            )
                            proc = subprocess.CompletedProcess(
                                command, process.returncode, stdout, stderr
                            )
                            break
                        except subprocess.TimeoutExpired:
                            if time.monotonic() >= deadline:
                                raise
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(self.tr("Could not read the sound in this file.")) from exc
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            # FFmpeg exits with 234 and "Output file does not contain any stream" for a
            # film without an audio track.
            if "does not contain any stream" in detail:
                raise RuntimeError(self.tr("This file has no sound to transcribe."))
            raise RuntimeError(detail or self.tr("Could not read the sound in this file."))
        if not proc.stdout:
            raise RuntimeError(self.tr("This file has no sound to transcribe."))
        import numpy as np

        audio = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32, copy=True)
        if audio.size < MIN_UTTERANCE_SECONDS * 16_000:
            raise RuntimeError(self.tr("The sound in this file is too short to transcribe."))
        return audio

    # -- transcription (worker thread) ------------------------------------

    def _transcribe_file(self, path: Path, job: _TranscriptionJob) -> None:
        try:
            audio = self._decode_audio_file(path, lambda: not self._is_active_job(job))
            if not self._is_active_job(job):
                return
            self._last_recording = audio.copy()
            self.latestRecordingChanged.emit()
        except Exception as exc:
            if self._is_active_job(job):
                self._workDone.emit(
                    job.id, "", str(exc), self.tr("Choose another audio or video file."), False, ""
                )
            return
        self._transcribe(audio, job)

    def _local_engine_args(
        self,
        model: CatalogModel,
        threads: int | None,
        device: str | None,
        directory: Path | None,
    ) -> tuple[int, str, Path]:
        threads = self._settings.stt_threads_value() if threads is None else threads
        device = self._settings.stt_device_value() if device is None else device
        if directory is None:
            directory = models_dir(self._settings.models_dir_value())
        return threads, device, directory

    def _loopback_allowed(self, model: CatalogModel | None) -> bool:
        """Whisper dictation may use the host service of this machine (opt-out setting)."""
        return (
            self.local_host is not None
            and model is not None
            and model.engine in ("fasterwhisper", "whispercpp")
            and self._settings.use_local_host_service_value()
        )

    def _local_host_likely(self, model: CatalogModel) -> bool:
        """Non-blocking hint for the prewarm: skip loading a second model copy."""
        return self._loopback_allowed(model) and bool(self.local_host.cached())

    def _loopback_target(self, job: _TranscriptionJob) -> tuple[str, str] | None:
        """(URL, token) of the healthy local host service for this job, else None.
        Worker thread: a stale detection blocks for up to a second."""
        if not self._loopback_allowed(job.model):
            return None
        return cast("tuple[str, str] | None", self.local_host.target())

    def _prewarm_local_engine(self, model: CatalogModel) -> LoadHandle | None:
        """Start loading the selected local model without blocking recording."""
        return self._start_local_engine_load(model)

    def _start_local_engine_load(
        self,
        model: CatalogModel,
        threads: int | None = None,
        device: str | None = None,
        directory: Path | None = None,
    ) -> LoadHandle | None:
        """Return the one shared load for ``model``, starting it if needed."""
        threads, device, directory = self._local_engine_args(model, threads, device, directory)
        key = local_engine_key(model, threads, device, directory)
        if self._shutting_down:
            raise _JobCancelled
        # Anything else the GUI loaded is stale now (e.g. a models_dir change,
        # which has no signal).
        self._engines.withdraw(Priority.LOCAL, keep={key})
        self._gui_key = key
        return self._engines.prewarm(
            model,
            threads=threads,
            device=device,
            models_dir=directory,
            priority=Priority.LOCAL,
        )

    def _acquire_local_engine(
        self,
        model: CatalogModel,
        prewarm: LoadHandle | None,
        *,
        threads: int,
        device: str,
        directory: Path,
        cancelled: Callable[[], bool],
    ) -> EngineLease:
        key = local_engine_key(model, threads, device, directory)
        if self._shutting_down:
            raise _JobCancelled
        self._engines.withdraw(Priority.LOCAL, keep={key})
        self._gui_key = key
        return self._engines.acquire(
            model,
            threads=threads,
            device=device,
            models_dir=directory,
            priority=Priority.LOCAL,
            cancelled=cancelled,
            prewarm=prewarm,
        )

    def _invalidate_engine(self) -> None:
        """Drop the GUI's interest in loaded/prewarming engines after a setting change."""
        self._recording_prewarm = None
        self._engines.withdraw(Priority.LOCAL)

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

    def _acquire_cloud_engine(
        self, engine_id: str, cancelled: Callable[[], bool]
    ) -> EngineLease:
        key: EngineKey = ("cloud", engine_id)
        self._engines.withdraw(Priority.LOCAL, keep={key})
        self._gui_key = key
        return self._engines.acquire_engine(
            key,
            lambda: self._new_cloud_engine(engine_id),
            priority=Priority.LOCAL,
            cancelled=cancelled,
        )

    def _new_remote_host_engine(self, target: tuple[str, str] | None = None) -> Any:
        from viska.core import secrets

        if target is not None:  # the host service of this machine: no proofreading here
            from viska.core.engines.remote import RemoteHostEngine

            engine = RemoteHostEngine(target[0], target[1], proofread=False)
            engine._progressive = self._settings.progressive_transcription_value()
            engine.load()
            return engine
        url = self._settings.remote_host_url_value()
        if not url:
            raise RemoteHostError(
                "no Viska host address set",
                hint=self.tr("Enter the host address under Remote GPU settings."),
                kind="config",
            )
        pin = self._settings.remote_host_pin_value() or None
        token = secrets.get_remote_host_token(url, pin)
        if not token:
            raise RemoteHostError(
                "no Viska host token stored",
                hint=self.tr("Add the host token under Remote GPU settings."),
                kind="config",
            )
        from viska.core.engines.remote import RemoteHostEngine

        engine = RemoteHostEngine(url, token, pin=pin)
        engine._progressive = self._settings.progressive_transcription_value()
        engine.load()
        return engine

    def _host_proofread_prompt(self) -> str:
        return (self._settings.proofread_custom_prompt_value()
                if self._settings.proofread_level_value() == "intuitive" else "")

    def _acquire_remote_host_engine(
        self, cancelled: Callable[[], bool], target: tuple[str, str] | None = None
    ) -> EngineLease:
        key: EngineKey = (
            (REMOTE_HOST_ENGINE_ID, target[0], "loopback")
            if target is not None
            else (
                REMOTE_HOST_ENGINE_ID,
                self._settings.remote_host_url_value(),
                "remote",
                *((pin,) if (pin := self._settings.remote_host_pin_value()) else ()),
            )
        )
        self._engines.withdraw(Priority.LOCAL, keep={key})
        self._gui_key = key
        return self._engines.acquire_engine(
            key,
            (lambda: self._new_remote_host_engine(target)) if target else (
                self._new_remote_host_engine
            ),
            priority=Priority.LOCAL,
            cancelled=cancelled,
        )

    def _remote_host_backed_off(self) -> bool:
        return time.monotonic() < self._remote_host_down_until

    def _fallback_to_local(
        self,
        job: _TranscriptionJob,
        prewarm: LoadHandle | None,
        cancelled: Callable[[], bool],
        error: EngineUnavailable,
        loopback: bool = False,
    ) -> EngineLease:
        """Serve this job from the local model after the host failed.

        Dictated text must never be lost, so the local model takes over
        (when the user allows it) and the user gets a non-fatal notice.
        Re-raises ``error`` when no fallback is possible.
        """
        if not self._is_active_job(job):
            raise _JobCancelled  # cancelled while the host was failing: no local rerun
        if job.model is None:
            raise error
        kind = getattr(error, "kind", "error")
        if loopback:  # automatic routing: quietly local, and stop trying for a while
            self.local_host.mark_failed()
            log.info("local_host_fallback kind=%s", kind)
        elif kind not in ("too_long", *_NO_BACKOFF_KINDS):
            self._remote_host_last_error = error
            self._remote_host_down_until = time.monotonic() + REMOTE_HOST_BACKOFF_SECONDS
        if not loopback:
            log.info("remote_host_fallback kind=%s", kind)
        if not loopback and self._is_active_job(job):
            if kind == "too_long":
                message = self.tr("Recording too long for the host — using the local model")
            elif kind == "auth":
                message = self.tr("The host rejected the token.")
            elif kind == "pin_mismatch":
                message = self.tr("This host's certificate has changed. Scan its QR code again.")
            else:
                message = self.tr("Host unreachable — using the local model")
            hint = (self.tr("Enter the current token under Remote GPU settings.")
                    if kind == "auth" else "" if kind == "pin_mismatch"
                    else getattr(error, "hint", ""))
            self.noticeOccurred.emit(message, hint)
        return self._acquire_local_engine(
            job.model,
            prewarm,
            threads=job.threads,
            device=job.device,
            directory=job.model_directory,
            cancelled=cancelled,
        )

    def _transcribe(
        self,
        audio: Any,
        job: _TranscriptionJob,
        prewarm: LoadHandle | None = None,
    ) -> None:
        pipeline_started = time.perf_counter()
        lease: EngineLease | None = None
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
                        self._workDone.emit(job.id, "", "", "", False, "")
                    return
                log.info(
                    "edge_vad_trimmed original_seconds=%.2f retained_seconds=%.2f "
                    "detector=%s",
                    original_seconds,
                    retained_seconds,
                    detector,
                )
            def cancelled() -> bool:
                return not self._is_active_job(job)

            if job.engine_id == "local":
                assert job.model is not None  # guarded by the caller
                loopback = self._loopback_target(job)
                if loopback is not None:
                    try:
                        lease = self._acquire_remote_host_engine(cancelled, loopback)
                    except EngineUnavailable as exc:
                        lease = self._fallback_to_local(
                            job, prewarm, cancelled, exc, loopback=True
                        )
                else:
                    lease = self._acquire_local_engine(
                        job.model,
                        prewarm,
                        threads=job.threads,
                        device=job.device,
                        directory=job.model_directory,
                        cancelled=cancelled,
                    )
            elif job.engine_id == REMOTE_HOST_ENGINE_ID:
                if not self._is_active_job(job):
                    raise _JobCancelled
                remote_error: EngineUnavailable | None = None
                if self._remote_host_backed_off():
                    # Keep the hint of the failure behind the backoff ("Is Tailscale
                    # connected?"), e.g. when the transcribe-while-speaking stream failed.
                    remote_error = RemoteHostError(
                        "the Viska host failed recently",
                        hint=getattr(self._remote_host_last_error, "hint", ""),
                        kind="unreachable",
                    )
                else:
                    try:
                        lease = self._acquire_remote_host_engine(cancelled)
                    except EngineUnavailable as exc:
                        remote_error = exc
                if remote_error is not None:
                    lease = self._fallback_to_local(job, prewarm, cancelled, remote_error)
            else:
                if not self._is_active_job(job):
                    raise _JobCancelled
                lease = self._acquire_cloud_engine(job.engine_id, cancelled)
            assert lease is not None
            engine = lease.engine
            if getattr(engine, "id", "") in ("whispercpp", "fasterwhisper"):
                engine.initial_prompt = ", ".join(self._settings.vocabulary_value())[:600]
            model_load_seconds = lease.load_seconds
            engine_wait_seconds = lease.wait_seconds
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
            try:
                result, chunk_count = _transcribe_with_long_form_chunks(
                    engine,
                    audio,
                    language,
                    on_segment if preview else None,
                    emit_preview if preview else None,
                    inference=lambda: cast(EngineLease, lease).inference(cancelled=cancelled),
                    transcribe_kwargs=(
                        {"proofread": job.host_proofreads,
                         "prompt": job.host_prompt}
                        if job.engine_id == REMOTE_HOST_ENGINE_ID and
                           getattr(engine, "id", "") == REMOTE_HOST_ENGINE_ID else {}
                    ),
                )
            except EngineUnavailable as exc:
                if getattr(engine, "id", "") != REMOTE_HOST_ENGINE_ID:
                    raise
                # The host failed mid-request: redo it with the local model.
                lease.release()
                lease = None
                lease = self._fallback_to_local(
                    job, prewarm, cancelled, exc, loopback=job.engine_id == "local"
                )
                engine = lease.engine
                result, chunk_count = _transcribe_with_long_form_chunks(
                    engine,
                    audio,
                    language,
                    on_segment if preview else None,
                    emit_preview if preview else None,
                    inference=lambda: lease.inference(cancelled=cancelled),
                )
            # A host's finished text is delivered as it came; the host filters its own.
            if job.filter_subtitle_phrases and result.final_text is None:
                kept = drop_edge_hallucinations(result.segments)
                if kept != result.segments:
                    log.info(
                        "edge_hallucinations_dropped segments_before=%d segments_after=%d",
                        len(result.segments), len(kept),
                    )
                    result = TranscribeResult(segments=kept, language=result.language)
            inference_seconds = time.perf_counter() - inference_started
            self._note_reported_language(job, result.language)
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
                self._workDone.emit(job.id, result.text, "", "",
                                    getattr(engine, "id", "") == REMOTE_HOST_ENGINE_ID
                                    and job.engine_id == REMOTE_HOST_ENGINE_ID,
                                    getattr(engine, "last_proofread_warning", None) or "")
        except _JobCancelled:
            pass
        except Exception as exc:
            hint = getattr(exc, "hint", "")
            if self._is_active_job(job):
                self._workDone.emit(job.id, "", str(exc), hint, False, "")
        finally:
            if lease is not None:
                lease.release()

    def _record_usage(self, engine: Any, model: CatalogModel | None, audio: Any) -> None:
        if self._tracker is None or not self._settings.usage_tracking_enabled_value():
            return
        if getattr(engine, "id", "") == REMOTE_HOST_ENGINE_ID:
            return  # the user's own host: no cloud usage or cost to record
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

    def _note_reported_language(self, job: _TranscriptionJob, language: str | None) -> None:
        """Remember what the engine says it heard; chunks that disagree cancel each other."""
        code = (language or "").casefold().replace("_", "-").split("-", 1)[0]
        if not code:
            return
        known = self._reported_languages.get(job.id, code)
        self._reported_languages[job.id] = code if known == code else "-"

    def _command_language_of(self, job: _TranscriptionJob) -> str:
        """The language whose spoken commands apply to this job's text, or ""."""
        reported = self._reported_languages.pop(job.id, "")
        if job.id in self._retargeted_jobs:
            self._retargeted_jobs.discard(job.id)
            return ""
        # Under automatic detection only a language the engine reported counts.
        return command_language(reported if job.command_language == "auto"
                                else job.command_language)

    # -- back on the GUI thread -------------------------------------------

    def _on_work_done(self, job_id: int, text: str, error: str, hint: str,
                      from_host: bool = False, warning: str = "") -> None:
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
            # A translating recording is finished by the host only when the host
            # really used the translation prompt; otherwise it is translated here.
            host_finished = from_host and job.host_owns_proofread and not (
                job.translate and (warning or not job.host_proofreads)
            )
            self.finalTextForDelivery.emit(
                text, is_live_recording, host_finished, self._command_language_of(job))
            if (from_host and job.host_proofreads and warning and not job.translate
                    and warning != PROMPT_NOT_SENT):
                reasons = {
                    "proofread_unavailable": self.tr("no proofreading is set up on the host"),
                    "proofread_failed": self.tr("proofreading failed on the host"),
                    "proofread_timeout": self.tr("proofreading timed out on the host"),
                }
                self.noticeOccurred.emit(
                    self.tr(
                        "The host could not proofread (%1). The text was inserted without proofreading."  # noqa: E501
                    ).replace("%1", reasons.get(warning, warning)), "")
        else:
            if is_live_recording and self._command_selection:
                self.errorOccurred.emit(self.tr("Rewrite failed; nothing was changed."), "")
            # A successful engine run can still produce no speech.  Its
            # captured target must never leak into the next dictation/import.
            self.deliveryAborted.emit(is_live_recording)

    def shutdown(self) -> None:
        self._media_pause.resume()
        self._cancel_progressive()
        if self._remote_stream is not None:
            self._remote_stream.cancel()
            self._remote_stream = None
        with self._job_lock:
            self._shutting_down = True
            self._active_job = None
        if self._recorder is not None and self._recorder.is_recording:
            self._recorder.stop()
        self._invalidate_engine()
        if self._owns_engines:
            self._engines.shutdown()
        self._cues.shutdown()  # stop fallback cue playback before the app exits
