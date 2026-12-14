"""S1-6: dictation pipeline — full flow with fake recorder and engine."""

import logging
import threading
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

import viska.core.dictation as dictation_mod  # noqa: E402
from viska.core.dictation import DictationService  # noqa: E402
from viska.core.engines.base import (  # noqa: E402
    EngineUnavailable,
    Segment,
    TranscribeResult,
)
from viska.core.models.catalog import CatalogModel, ModelLicense  # noqa: E402
from viska.core.progressive import ProgressiveSegmenter  # noqa: E402
from viska.core.settings import SettingsService  # noqa: E402
from viska.core.state import AppController, AppState  # noqa: E402

FAKE_MODEL = CatalogModel(
    id="fake-model",
    name="Fake Model",
    engine="whispercpp",
    format="ggml",
    languages=("sv",),
    tier="tiny",
    recommended=True,
    url="https://example.org/fake.bin",
    sha256="0" * 64,
    size_bytes=1,
    license=ModelLicense("MIT", ""),
)


class TestFfmpegResolution:
    def test_path_result_takes_priority(self, monkeypatch) -> None:
        path_ffmpeg = Path("/custom/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.shutil, "which", lambda name: str(path_ffmpeg))
        monkeypatch.setattr(dictation_mod.sys, "platform", "darwin")
        monkeypatch.setattr(dictation_mod, "_is_executable_file", lambda path: True)

        assert dictation_mod._resolve_ffmpeg() == str(path_ffmpeg)

    def test_macos_uses_homebrew_fallback(self, monkeypatch) -> None:
        homebrew_ffmpeg = Path("/opt/homebrew/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.shutil, "which", lambda name: None)
        monkeypatch.setattr(dictation_mod.sys, "platform", "darwin")
        monkeypatch.setattr(
            dictation_mod,
            "_is_executable_file",
            lambda path: path == homebrew_ffmpeg,
        )

        assert dictation_mod._resolve_ffmpeg() == str(homebrew_ffmpeg)

    def test_frozen_macos_app_uses_its_own_ffmpeg_before_path_and_homebrew(
        self, monkeypatch, tmp_path
    ) -> None:
        bundled = tmp_path / "ffmpeg" / "ffmpeg"
        bundled.parent.mkdir()
        bundled.write_bytes(b"fake executable")
        monkeypatch.setattr(dictation_mod.sys, "platform", "darwin")
        monkeypatch.setattr(dictation_mod.sys, "_MEIPASS", str(tmp_path), raising=False)
        monkeypatch.setattr(dictation_mod.shutil, "which", lambda name: "/custom/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod, "_is_executable_file", lambda path: True)

        assert dictation_mod._resolve_ffmpeg() == str(bundled)

    def test_frozen_macos_app_without_bundled_ffmpeg_falls_back(
        self, monkeypatch, tmp_path
    ) -> None:
        homebrew_ffmpeg = Path("/opt/homebrew/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.sys, "platform", "darwin")
        monkeypatch.setattr(dictation_mod.sys, "_MEIPASS", str(tmp_path), raising=False)
        monkeypatch.setattr(dictation_mod.shutil, "which", lambda name: None)
        monkeypatch.setattr(
            dictation_mod, "_is_executable_file", lambda path: path == homebrew_ffmpeg
        )

        assert dictation_mod._resolve_ffmpeg() == str(homebrew_ffmpeg)

    def test_bundled_ffmpeg_is_ignored_on_linux(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(dictation_mod.sys, "platform", "linux")
        monkeypatch.setattr(dictation_mod.sys, "_MEIPASS", str(tmp_path), raising=False)
        monkeypatch.setattr(dictation_mod.shutil, "which", lambda name: None)
        monkeypatch.setattr(dictation_mod, "_is_executable_file", lambda path: True)

        assert dictation_mod._resolve_ffmpeg() is None

    def test_non_macos_does_not_use_macos_fallback(self, monkeypatch) -> None:
        monkeypatch.setattr(dictation_mod.shutil, "which", lambda name: None)
        monkeypatch.setattr(dictation_mod.sys, "platform", "linux")
        monkeypatch.setattr(dictation_mod, "_is_executable_file", lambda path: True)

        assert dictation_mod._resolve_ffmpeg() is None


class FakeRecorder(QObject):
    levelChanged = Signal(float)
    frameCaptured = Signal(object)
    errorOccurred = Signal(str)

    def __init__(self, utterance_seconds: float = 1.0) -> None:
        super().__init__()
        self._recording = False
        self.utterance = np.zeros(int(utterance_seconds * 16_000), dtype=np.float32)

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(self, device_name: str = "default") -> bool:
        self._recording = True
        return True

    def stop(self):
        self._recording = False
        return self.utterance


class FakeEngine:
    id = "whispercpp"
    instances: list["FakeEngine"] = []
    fail_with: Exception | None = None
    load_started = threading.Event()
    load_release: threading.Event | None = None
    transcript = [Segment("Hej", 0, 500), Segment("världen", 500, 900)]

    def __init__(self, model_path, threads=0, device="auto"):
        self.model_path = model_path
        self.threads = threads
        self.device = device
        self.loaded = False
        self.unload_calls = 0
        self.language = None
        type(self).instances.append(self)

    def load(self):
        type(self).load_started.set()
        if type(self).load_release is not None:
            type(self).load_release.wait(timeout=5)
        if type(self).fail_with is not None:
            raise type(self).fail_with
        self.loaded = True

    def unload(self):
        self.unload_calls += 1
        self.loaded = False

    def transcribe(self, audio, language=None, on_segment=None):
        self.language = language
        for segment in type(self).transcript:
            if on_segment:
                on_segment(segment)
        return TranscribeResult(segments=list(type(self).transcript))


class ChunkEchoEngine:
    id = "whispercpp"

    def __init__(self) -> None:
        self.calls: list[int] = []

    def transcribe(self, audio, language=None, on_segment=None):
        index = len(self.calls)
        self.calls.append(int(audio.size))
        segments = [
            Segment(f"early{index}", 0, 1000),
            Segment(f"keep{index}", 3000, 4000),
        ]
        for segment in segments:
            if on_segment is not None:
                on_segment(segment)
        return TranscribeResult(segments=segments, language=language)


class FakeEdgeVad:
    name = "fake-silero"

    def reset(self) -> None:
        pass

    def prob(self, frame) -> float:
        return float(np.any(frame))


class NoSpeechVad(FakeEdgeVad):
    def prob(self, frame) -> float:
        return 0.0


@pytest.fixture
def service(qapp, tmp_path, monkeypatch):
    import viska.core.engines.whispercpp as wcpp

    FakeEngine.instances = []
    FakeEngine.fail_with = None
    FakeEngine.load_started = threading.Event()
    FakeEngine.load_release = None
    monkeypatch.setattr(wcpp, "WhisperCppEngine", FakeEngine)
    monkeypatch.setattr(dictation_mod, "select_model", lambda *a, **kw: FAKE_MODEL)
    settings = SettingsService(tmp_path / "config.json")
    settings.vadEnabled = False  # frame-driven auto-stop is tested in test_vad.py
    controller = AppController()
    svc = DictationService(controller, settings)
    svc._recorder = FakeRecorder()
    svc._recorder.levelChanged.connect(svc._set_level)
    svc._recorder.frameCaptured.connect(svc._on_frame)
    svc._recorder.errorOccurred.connect(svc._on_recorder_error)
    yield svc, controller, settings
    svc.shutdown()


def test_progressive_language_change_finishes_and_allows_next_job(
    service, qtbot, monkeypatch
) -> None:
    svc, controller, settings = service
    settings.progressiveTranscription = True
    monkeypatch.setattr(FakeEngine, "id", "whispercpp", raising=False)
    language = ["sv"]
    monkeypatch.setattr(svc, "transcription_language", lambda: language[0])
    svc.startListening()
    assert svc._progressive_job is not None
    language[0] = "en"
    with qtbot.waitSignal(svc.finalText, timeout=5000):
        svc.stopListening()
    assert controller.app_state is AppState.IDLE
    svc.startListening()
    assert controller.app_state is AppState.LISTENING
    with qtbot.waitSignal(svc.finalText, timeout=5000):
        svc.stopListening()


def test_progressive_stop_feeds_remaining_samples(service, qtbot, monkeypatch) -> None:
    svc, _, settings = service
    settings.progressiveTranscription = True
    monkeypatch.setattr(FakeEngine, "id", "whispercpp", raising=False)
    svc.startListening()
    segmenter = svc._progressive
    assert segmenter is not None
    fed: list[int] = []
    original = segmenter.feed

    def capture(block):
        fed.append(len(block))
        return original(block)

    monkeypatch.setattr(segmenter, "feed", capture)
    svc._on_frame(svc._recorder.utterance[:1000])
    with qtbot.waitSignal(svc.finalText, timeout=5000):
        svc.stopListening()
    assert fed == [1000, len(svc._recorder.utterance) - 1000]


def test_progressive_delivers_the_whole_transcript_once_for_proofreading(
    service, qtbot, monkeypatch
) -> None:
    # Pieces are transcribed while the user speaks, but proofreading (in the
    # FinalizationPipeline behind finalTextForDelivery) must get the whole dictation at
    # once: the intuitive prompt relies on the larger context.
    svc, _, settings = service
    settings.progressiveTranscription = True
    monkeypatch.setattr(dictation_mod, "ProgressiveSegmenter",
                        lambda: ProgressiveSegmenter(FakeEdgeVad()))
    calls: list[int] = []
    original = FakeEngine.transcribe

    def counting(self, audio, language=None, on_segment=None):
        calls.append(int(audio.size))
        return original(self, audio, language, on_segment)

    monkeypatch.setattr(FakeEngine, "transcribe", counting)
    svc._recorder.utterance = np.full(40 * 16_000, 0.2, dtype=np.float32)
    delivered: list[str] = []
    svc.finalTextForDelivery.connect(lambda text, *_: delivered.append(text))
    svc.startListening()
    svc._on_frame(svc._recorder.utterance[: 35 * 16_000])
    qtbot.waitUntil(lambda: len(calls) >= 1, timeout=5000)
    assert delivered == []  # nothing is proofread or delivered while recording
    with qtbot.waitSignal(svc.finalText, timeout=5000):
        svc.stopListening()
    qtbot.waitUntil(lambda: len(delivered) == 1, timeout=5000)
    assert len(calls) >= 2
    assert delivered == ["Hej världen Hej världen"]


def _block_progressive_engine(svc, monkeypatch):
    """Make every transcription hang until ``release`` is set; record lease releases."""
    from viska.core.engines.manager import EngineLease

    monkeypatch.setattr(dictation_mod, "ProgressiveSegmenter",
                        lambda: ProgressiveSegmenter(FakeEdgeVad()))
    entered = threading.Event()
    release = threading.Event()

    def blocking(self, audio, language=None, on_segment=None):
        entered.set()
        release.wait(timeout=20)
        return TranscribeResult(segments=list(type(self).transcript))

    monkeypatch.setattr(FakeEngine, "transcribe", blocking)
    released: list[object] = []
    original_release = EngineLease.release

    def tracking_release(self) -> None:
        released.append(self)
        original_release(self)

    monkeypatch.setattr(EngineLease, "release", tracking_release)
    svc._recorder.utterance = np.full(40 * 16_000, 0.2, dtype=np.float32)
    return entered, release, released


def test_progressive_wait_limit_scales_with_the_recording() -> None:
    assert dictation_mod.progressive_wait_limit(0) == 120.0
    assert dictation_mod.progressive_wait_limit(30) == 120.0
    assert dictation_mod.progressive_wait_limit(100) == 300.0


def test_progressive_hung_worker_times_out_and_keeps_the_recording(
    service, qtbot, monkeypatch, caplog
) -> None:
    svc, controller, settings = service
    settings.progressiveTranscription = True
    monkeypatch.setattr(dictation_mod, "PROGRESSIVE_WAIT_MIN_SECONDS", 0.5)
    monkeypatch.setattr(dictation_mod, "PROGRESSIVE_WAIT_AUDIO_FACTOR", 0.0)
    entered, release, released = _block_progressive_engine(svc, monkeypatch)
    finals: list[str] = []
    svc.finalText.connect(finals.append)
    try:
        svc.startListening()
        svc._on_frame(svc._recorder.utterance[: 35 * 16_000])
        qtbot.waitUntil(entered.is_set, timeout=5000)
        with caplog.at_level(logging.WARNING, logger="viska.dictation"), \
                qtbot.waitSignal(svc.errorOccurred, timeout=5000) as error:
            svc.stopListening()
        assert error.args == [
            "Transcription timed out",
            "Transcription did not finish in time; the recording is kept so you can try again.",
        ]
        assert "progressive_wait_timeout" in caplog.text
        assert controller.app_state is AppState.ERROR
        assert svc.hasLastRecording
        assert len(svc._last_recording) == 40 * 16_000
        assert not svc._has_active_job()  # a new recording can start
        # The hung worker is still inside the engine: its lease must stay held.
        assert released == []
    finally:
        release.set()
    qtbot.waitUntil(lambda: len(released) == 1, timeout=5000)
    qtbot.wait(100)
    assert finals == []  # the late result is never delivered


def test_progressive_cancel_stops_waiting_for_a_hung_worker(
    service, qtbot, monkeypatch
) -> None:
    svc, controller, settings = service
    settings.progressiveTranscription = True
    entered, release, released = _block_progressive_engine(svc, monkeypatch)
    errors: list[tuple[str, str]] = []
    svc.errorOccurred.connect(lambda message, hint: errors.append((message, hint)))
    try:
        svc.startListening()
        svc._on_frame(svc._recorder.utterance[: 35 * 16_000])
        qtbot.waitUntil(entered.is_set, timeout=5000)
        svc.stopListening()
        final_job = svc._worker
        assert final_job is not None
        assert controller.app_state is AppState.TRANSCRIBING
        svc.cancelTranscription()
        final_job.join(timeout=2)
        assert not final_job.is_alive()  # no longer stuck behind the worker
        assert controller.app_state is AppState.IDLE
        assert released == []  # the running inference keeps its engine
    finally:
        release.set()
    qtbot.waitUntil(lambda: len(released) == 1, timeout=5000)
    assert errors == []


def test_progressive_pieces_without_speech_never_reach_the_model(service, monkeypatch) -> None:
    import viska.core.vad as vad_mod

    svc, _, settings = service
    settings.vadEnabled = True
    job = svc._begin_job(True, "local", FAKE_MODEL)
    assert job is not None

    class Quiet(vad_mod.VadBackend):
        name = "silero"

        def prob(self, frame):
            return 0.0

    class Loud(Quiet):
        def prob(self, frame):
            return 1.0 if np.abs(frame).max() > 0.05 else 0.0

    monkeypatch.setattr(vad_mod, "create_silero_vad", lambda: Quiet())
    room = np.full(16000, 0.01, np.float32)
    # Silence before the stop key: skipped, so Whisper cannot invent an outro.
    assert svc._progressive_speech(room, job) is None

    svc._progressive_trim_vad = Loud()
    piece = np.concatenate([room, np.full(8000, 0.2, np.float32), room, room])
    trimmed = svc._progressive_speech(piece, job)
    assert trimmed is not None
    # Speech plus 0.3 s padding on each side (to the 512-sample VAD frame);
    # the long silent tail is gone.
    assert abs(trimmed.size - (8000 + 2 * 4800)) <= 512
    # VAD off: the piece is passed through untouched.
    assert svc._progressive_speech(room, replace(job, vad_enabled=False)) is room


class TestFlow:
    def test_edge_guard_uses_immutable_live_local_whisper_snapshot(self, service) -> None:
        svc, _, settings = service
        settings.vadEnabled = True
        job = svc._begin_job(True, "local", FAKE_MODEL)
        assert job is not None
        settings.vadEnabled = False

        assert job.vad_enabled
        assert svc._uses_edge_vad(job)
        assert not svc._uses_edge_vad(replace(job, is_live_recording=False))
        # Cloud STT is trimmed too: silent edges cost upload time and money.
        assert svc._uses_edge_vad(replace(job, engine_id="groq", model=None))
        assert not svc._uses_edge_vad(replace(job, engine_id="groq", vad_enabled=False))
        assert not svc._uses_edge_vad(replace(job, filter_subtitle_phrases=False, model=None))

    def test_live_edge_guard_nonzero_no_speech_skips_transcription(
        self, service, monkeypatch, qtbot
    ) -> None:
        import viska.core.vad as vad_mod

        svc, controller, settings = service
        settings.vadEnabled = True
        svc._recorder.utterance = np.full(16_000, 1e-5, dtype=np.float32)
        calls: list[np.ndarray] = []

        def transcribe(self, audio, language=None, on_segment=None):
            calls.append(audio)
            return TranscribeResult(segments=list(FakeEngine.transcript))

        monkeypatch.setattr(vad_mod, "create_silero_vad", lambda: NoSpeechVad())
        monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
        with qtbot.assertNotEmitted(svc.finalText, wait=100):
            svc.startListening()
            svc.stopListening()
            qtbot.waitUntil(lambda: controller.app_state is AppState.IDLE, timeout=5000)

        assert calls == []

    def test_live_whisper_edge_guard_runs_without_auto_stop(
        self, service, monkeypatch, qtbot
    ) -> None:
        import viska.core.vad as vad_mod

        svc, _, settings = service
        settings.vadEnabled = True
        settings.silenceAutostopSeconds = 0
        settings.usageTrackingEnabled = True
        audio = np.zeros(16_000 * 3, dtype=np.float32)
        audio[16_000 : 32_000] = 0.1
        svc._recorder.utterance = audio
        captured: list[np.ndarray] = []
        usage: list[tuple[tuple, dict]] = []

        class Tracker:
            def record(self, *args, **kwargs) -> None:
                usage.append((args, kwargs))

        svc._tracker = Tracker()

        def transcribe(self, received, language=None, on_segment=None):
            captured.append(received.copy())
            return TranscribeResult(segments=list(FakeEngine.transcript))

        monkeypatch.setattr(vad_mod, "create_silero_vad", lambda: FakeEdgeVad())
        monkeypatch.setattr(FakeEngine, "transcribe", transcribe)

        svc.startListening()
        assert svc._autostop is None
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        assert captured
        assert captured[0].size < audio.size
        assert np.array_equal(svc._last_recording, audio)
        assert usage[-1][1]["audio_ms"] == 3000

    def test_live_edge_guard_silence_skips_transcription(self, service, monkeypatch, qtbot) -> None:
        import viska.core.vad as vad_mod

        svc, controller, settings = service
        settings.vadEnabled = True
        svc._recorder.utterance = np.zeros(16_000, dtype=np.float32)
        calls: list[np.ndarray] = []

        def transcribe(self, audio, language=None, on_segment=None):
            calls.append(audio)
            return TranscribeResult(segments=list(FakeEngine.transcript))

        monkeypatch.setattr(vad_mod, "create_silero_vad", lambda: FakeEdgeVad())
        monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
        with qtbot.assertNotEmitted(svc.finalText, wait=100):
            svc.startListening()
            svc.stopListening()
            qtbot.waitUntil(lambda: controller.app_state is AppState.IDLE, timeout=5000)

        assert calls == []
        assert np.array_equal(svc._last_recording, svc._recorder.utterance)

    def test_edge_guard_is_disabled_with_vad(self, service, monkeypatch, qtbot) -> None:
        import viska.core.vad as vad_mod

        svc, _, settings = service
        audio = np.zeros(16_000 * 2, dtype=np.float32)
        audio[16_000 // 2 : 16_000] = 0.1
        svc._recorder.utterance = audio
        captured: list[np.ndarray] = []

        def transcribe(self, received, language=None, on_segment=None):
            captured.append(received.copy())
            return TranscribeResult(segments=list(FakeEngine.transcript))

        monkeypatch.setattr(vad_mod, "create_silero_vad", lambda: FakeEdgeVad())
        monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        assert captured[0].size == audio.size

    def test_external_paste_target_is_captured_when_recording_stops(self, service, qtbot) -> None:
        svc, _, _ = service
        with qtbot.assertNotEmitted(svc.preparingDelivery):
            svc.startListening()
        with qtbot.waitSignal(svc.preparingDelivery, timeout=1000):
            svc.stopListening()

    def test_full_dictation_flow(self, service, qtbot) -> None:
        svc, controller, settings = service
        partials: list[str] = []
        svc.partialText.connect(partials.append)

        svc.startListening()
        assert controller.app_state is AppState.LISTENING
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            svc.stopListening()
        assert blocker.args == ["Hej världen"]
        assert controller.app_state is AppState.IDLE
        assert partials and partials[-1] == "Hej världen"

    def test_empty_live_result_aborts_its_delivery_context(self, service, qtbot) -> None:
        svc, _, _ = service
        job = svc._begin_job(True, "local", FAKE_MODEL)
        assert job is not None
        with qtbot.waitSignal(svc.deliveryAborted, timeout=1000) as blocker:
            svc._on_work_done(job.id, "", "", "")
        assert blocker.args == [True]

    def test_file_result_is_marked_in_app_for_delivery(self, service, qtbot) -> None:
        svc, _, _ = service
        job = svc._begin_job(False, "local", FAKE_MODEL)
        assert job is not None
        with qtbot.waitSignal(svc.finalTextForDelivery, timeout=1000) as blocker:
            svc._on_work_done(job.id, "imported text", "", "")
        assert blocker.args == ["imported text", False, False, "sv"]  # the dictation language

    def test_stale_or_duplicate_work_completion_is_ignored(self, service, qtbot) -> None:
        svc, _, _ = service
        received: list[str] = []
        svc.finalText.connect(received.append)
        job = svc._begin_job(False, "local", FAKE_MODEL)
        assert job is not None

        svc._on_work_done(job.id + 1, "stale", "", "")
        with qtbot.waitSignal(svc.finalText, timeout=1000):
            svc._on_work_done(job.id, "accepted", "", "")
        svc._on_work_done(job.id, "duplicate", "", "")

        shutdown_job = svc._begin_job(False, "local", FAKE_MODEL)
        assert shutdown_job is not None
        svc.shutdown()
        svc._on_work_done(shutdown_job.id, "after shutdown", "", "")

        assert received == ["accepted"]

    def test_toggle_round_trip(self, service, qtbot) -> None:
        svc, controller, _ = service
        svc.toggle()
        assert controller.app_state is AppState.LISTENING
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.toggle()
        assert controller.app_state is AppState.IDLE

    def test_language_hint_reaches_engine(self, service, qtbot) -> None:
        svc, controller, settings = service
        settings.languageHint = "sv"
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert FakeEngine.instances[-1].language == "sv"

    def test_batch_mode_suppresses_partial_preview(self, service, qtbot) -> None:
        svc, controller, settings = service
        settings.transcriptionMode = "batch"
        partials: list[str] = []
        svc.partialText.connect(partials.append)

        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            svc.stopListening()

        assert blocker.args == ["Hej världen"]
        assert partials == []

    def test_engine_is_reused_between_utterances(self, service, qtbot) -> None:
        svc, controller, _ = service
        for _ in range(2):
            svc.startListening()
            with qtbot.waitSignal(svc.finalText, timeout=5000):
                svc.stopListening()
        assert len(FakeEngine.instances) == 1

    def test_model_directory_change_uses_a_distinct_engine_key(
        self, service, tmp_path, qtbot
    ) -> None:
        svc, _, settings = service
        first_dir = tmp_path / "first-models"
        second_dir = tmp_path / "second-models"
        settings._settings.models_dir = str(first_dir)
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        settings._settings.models_dir = str(second_dir)
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        assert len(FakeEngine.instances) == 2
        assert FakeEngine.instances[0].model_path.parent == first_dir
        assert FakeEngine.instances[1].model_path.parent == second_dir

    def test_local_model_prewarm_does_not_block_recording_start(self, service, qtbot) -> None:
        svc, controller, _ = service
        FakeEngine.load_release = threading.Event()

        svc.startListening()

        assert controller.app_state is AppState.LISTENING
        assert svc._recorder.is_recording
        assert FakeEngine.load_started.wait(timeout=1)
        assert len(FakeEngine.instances) == 1

        FakeEngine.load_release.set()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

    def test_stop_reuses_inflight_prewarm_without_second_load(self, service, qtbot) -> None:
        svc, _, _ = service
        FakeEngine.load_release = threading.Event()
        svc.startListening()
        assert FakeEngine.load_started.wait(timeout=1)

        svc.stopListening()
        assert len(FakeEngine.instances) == 1
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            FakeEngine.load_release.set()
        assert len(FakeEngine.instances) == 1

    def test_dispatched_local_job_ignores_later_engine_and_language_changes(
        self, service, qtbot
    ) -> None:
        svc, _, settings = service
        FakeEngine.load_release = threading.Event()
        settings.languageHint = "sv"
        settings.transcriptionMode = "batch"
        partials: list[str] = []
        svc.partialText.connect(partials.append)
        svc.startListening()
        assert FakeEngine.load_started.wait(timeout=1)

        svc.stopListening()
        settings.engine = "groq"
        settings.languageHint = "en"
        settings.sttDevice = "cpu"
        settings.transcriptionMode = "streaming"
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            FakeEngine.load_release.set()

        assert FakeEngine.instances[-1].language == "sv"
        assert FakeEngine.instances[-1].device == "auto"
        assert partials == []

    def test_active_job_blocks_dispatch_after_controller_reset(
        self, service, tmp_path, qtbot
    ) -> None:
        svc, controller, _ = service
        source = tmp_path / "audio.wav"
        source.write_bytes(b"audio")
        FakeEngine.load_release = threading.Event()
        svc.startListening()
        assert FakeEngine.load_started.wait(timeout=1)
        svc.stopListening()

        controller.reset()
        svc.startListening()
        assert controller.app_state is AppState.IDLE
        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.transcribeAudioFile(str(source))
        assert blocker.args[0] == "Viska is busy"

        with qtbot.waitSignal(svc.finalText, timeout=5000):
            FakeEngine.load_release.set()

    def test_shutdown_discards_blocked_prewarm_without_reloading(self, service, qtbot) -> None:
        svc, _, _ = service
        FakeEngine.load_release = threading.Event()
        received: list[str] = []
        svc.finalText.connect(received.append)
        svc.startListening()
        assert FakeEngine.load_started.wait(timeout=1)
        svc.stopListening()
        worker = svc._worker
        assert worker is not None

        svc.shutdown()
        qtbot.waitUntil(lambda: not worker.is_alive(), timeout=1000)
        assert len(FakeEngine.instances) == 1
        FakeEngine.load_release.set()
        qtbot.waitUntil(lambda: FakeEngine.instances[0].unload_calls == 1, timeout=1000)

        assert len(FakeEngine.instances) == 1
        assert FakeEngine.instances[0].unload_calls == 1
        assert received == []

    def test_shutdown_suppresses_blocked_inference_delivery(
        self, service, monkeypatch, qtbot
    ) -> None:
        svc, _, _ = service
        inference_started = threading.Event()
        inference_release = threading.Event()

        def block_inference(self, audio, language=None, on_segment=None):
            self.language = language
            inference_started.set()
            inference_release.wait(timeout=5)
            return TranscribeResult(segments=list(FakeEngine.transcript))

        monkeypatch.setattr(FakeEngine, "transcribe", block_inference)
        received: list[str] = []
        svc.finalText.connect(received.append)
        svc.startListening()
        svc.stopListening()
        assert inference_started.wait(timeout=1)

        svc.shutdown()
        inference_release.set()
        qtbot.waitUntil(lambda: not FakeEngine.instances[0].loaded, timeout=1000)

        assert received == []

    def test_shutdown_prevents_starting_a_new_prewarm(self, service) -> None:
        svc, _, _ = service
        model = svc.current_model()
        assert model is not None
        svc.shutdown()
        with pytest.raises(dictation_mod._JobCancelled):
            svc._start_local_engine_load(model)
        assert FakeEngine.instances == []

    def test_retry_after_worker_error_releases_job_slot(self, service, qtbot) -> None:
        svc, _, _ = service
        FakeEngine.fail_with = EngineUnavailable("broken", hint="fix it")
        svc.startListening()
        with qtbot.waitSignal(svc.errorOccurred, timeout=5000):
            svc.stopListening()
        assert svc.hasLastRecording

        FakeEngine.fail_with = None
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            svc.stopListening()
        assert blocker.args == ["Hej världen"]

    def test_prewarm_failure_is_reported_when_transcribing_not_when_recording(
        self, service, qtbot
    ) -> None:
        svc, controller, _ = service
        FakeEngine.fail_with = EngineUnavailable("broken", hint="fix it like this")

        with qtbot.assertNotEmitted(svc.errorOccurred, wait=100):
            svc.startListening()
        assert controller.app_state is AppState.LISTENING

        with qtbot.waitSignal(svc.errorOccurred, timeout=5000) as blocker:
            svc.stopListening()
        assert blocker.args == ["broken", "fix it like this"]

    def test_device_change_retires_cached_engine_before_next_dictation(
        self, service, qtbot
    ) -> None:
        svc, _, settings = service
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        old_engine = FakeEngine.instances[0]
        assert old_engine.loaded

        settings.sttDevice = "cpu"
        # finalText is delivered on the Qt thread just before the worker's
        # finally block releases its engine lease. Wait for that intentional
        # handoff instead of racing it on faster/slower CI runners.
        qtbot.waitUntil(lambda: not old_engine.loaded, timeout=1000)

        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert len(FakeEngine.instances) == 2

    def test_device_change_while_prewarming_does_not_publish_stale_engine(
        self, service, qtbot
    ) -> None:
        svc, _, settings = service
        FakeEngine.load_release = threading.Event()
        svc.startListening()
        assert FakeEngine.load_started.wait(timeout=1)

        settings.sttDevice = "cpu"
        svc.stopListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            FakeEngine.load_release.set()

        assert len(FakeEngine.instances) == 2
        assert not FakeEngine.instances[0].loaded
        assert FakeEngine.instances[1].loaded

    def test_transcription_log_separates_model_and_inference_timing(
        self, service, qtbot, caplog
    ) -> None:
        svc, _, _ = service
        with caplog.at_level(logging.INFO, logger="viska.dictation"):
            svc.startListening()
            with qtbot.waitSignal(svc.finalText, timeout=5000):
                svc.stopListening()

        completed = [
            record.message
            for record in caplog.records
            if "transcription_complete" in record.message
        ]
        assert completed
        assert "model_load_seconds=" in completed[-1]
        assert "inference_seconds=" in completed[-1]
        assert "pipeline_seconds=" in completed[-1]

    def test_too_short_utterance_is_dropped(self, service, qtbot) -> None:
        svc, controller, _ = service
        svc._recorder.utterance = np.zeros(100, dtype=np.float32)
        svc.startListening()
        with qtbot.assertNotEmitted(svc.finalText, wait=300):
            svc.stopListening()
        assert controller.app_state is AppState.IDLE
        assert not svc.hasLastRecording

    def test_latest_recording_exports_as_wav(self, service, tmp_path, qtbot) -> None:
        svc, _, _ = service
        svc._recorder.utterance = np.linspace(-0.5, 0.5, 16_000, dtype=np.float32)
        target = tmp_path / "take"

        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        assert svc.hasLastRecording
        assert svc.saveLastRecording(str(target), "wav")
        wav_path = tmp_path / "take.wav"
        with wave.open(str(wav_path), "rb") as wf:
            assert wf.getframerate() == 16_000
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getnframes() == 16_000

    def test_latest_recording_exports_as_ogg(self, service, tmp_path, monkeypatch, qtbot) -> None:
        svc, _, _ = service
        svc._recorder.utterance = np.linspace(-0.25, 0.25, 16_000, dtype=np.float32)
        target = tmp_path / "take"
        calls: list[list[str]] = []

        def fake_run(args, **_kwargs):
            calls.append(list(args))
            out_path = Path(args[-1])
            out_path.write_bytes(b"OggSfake")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.subprocess, "run", fake_run)

        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        assert svc.saveLastRecording(str(target), "ogg")
        ogg_path = tmp_path / "take.ogg"
        assert ogg_path.read_bytes().startswith(b"OggS")
        assert calls and calls[0][0] == "/usr/bin/ffmpeg"
        temporary_output = Path(calls[0][-1])
        assert temporary_output != ogg_path
        assert temporary_output.parent == ogg_path.parent
        assert not temporary_output.exists()

    def test_ogg_export_requires_ffmpeg(self, service, tmp_path, monkeypatch, qtbot) -> None:
        svc, _, _ = service
        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: None)

        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.saveLastRecording(str(tmp_path / "take"), "ogg")
        assert "FFmpeg" in blocker.args[0]

    def test_save_without_recording_reports_error(self, service, tmp_path, qtbot) -> None:
        svc, _, _ = service
        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.saveLastRecording(str(tmp_path / "missing.wav"), "wav")
        assert blocker.args[0] == "No recording available"

    def test_audio_file_transcribes_with_selected_engine(
        self, service, tmp_path, monkeypatch, qtbot
    ) -> None:
        svc, controller, _ = service
        source = tmp_path / "interview.ogg"
        source.write_bytes(b"not really ogg")
        decoded = np.linspace(-0.2, 0.2, 16_000, dtype=np.float32)
        monkeypatch.setattr(svc, "_decode_audio_file", lambda path, cancelled=None: decoded)

        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            assert svc.transcribeAudioFile(str(source))

        assert blocker.args == ["Hej världen"]
        assert controller.app_state is AppState.IDLE
        assert svc.hasLastRecording
        assert FakeEngine.instances[-1].language == "sv"

    def _import_in(self, svc, tmp_path, monkeypatch, qtbot, language: str):
        """Run one import and return the job the worker received."""
        source = tmp_path / "clip.ogg"
        source.write_bytes(b"not really ogg")
        decoded = np.linspace(-0.2, 0.2, 16_000, dtype=np.float32)
        monkeypatch.setattr(svc, "_decode_audio_file", lambda path, cancelled=None: decoded)
        jobs: list = []
        original = svc._transcribe_file
        monkeypatch.setattr(
            svc, "_transcribe_file", lambda path, job: (jobs.append(job), original(path, job))
        )
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            assert svc.transcribeAudioFileIn(str(source), language)
        return jobs[0]

    def test_import_language_picks_model_and_engine_language(
        self, service, tmp_path, monkeypatch, qtbot
    ) -> None:
        svc, _, settings = service
        english = replace(FAKE_MODEL, id="english-model", languages=("en",))
        asked: list[str] = []
        monkeypatch.setattr(
            svc, "model_for_language", lambda code: (asked.append(code), english)[1]
        )
        before = settings.active_language_value()

        job = self._import_in(svc, tmp_path, monkeypatch, qtbot, "en")

        assert asked == ["en"]
        assert job.model is english
        assert job.language == job.command_language == "en"
        assert FakeEngine.instances[-1].language == "en"
        assert settings.active_language_value() == before  # the dictation language is untouched

    def test_import_without_language_uses_the_dictation_language(
        self, service, tmp_path, monkeypatch, qtbot
    ) -> None:
        svc, _, settings = service
        monkeypatch.setattr(
            svc, "model_for_language",
            lambda code: pytest.fail("the dictation language must use current_model()"),
        )
        monkeypatch.setattr(settings, "active_language_value", lambda: "sv")

        job = self._import_in(svc, tmp_path, monkeypatch, qtbot, "")

        assert job.model is FAKE_MODEL
        assert job.language == "sv"
        assert FakeEngine.instances[-1].language == "sv"

    def test_import_language_without_model_is_a_clear_error(
        self, service, tmp_path, qtbot, monkeypatch
    ) -> None:
        svc, controller, _ = service
        source = tmp_path / "clip.ogg"
        source.write_bytes(b"audio")
        monkeypatch.setattr(svc, "model_for_language", lambda code: None)

        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.transcribeAudioFileIn(str(source), "de")

        assert blocker.args[0] == "No speech model installed for Deutsch"
        assert controller.app_state is not AppState.TRANSCRIBING
        assert not svc._has_active_job()

    def test_import_unknown_language_is_rejected(self, service, tmp_path, qtbot) -> None:
        svc, _, _ = service
        source = tmp_path / "clip.ogg"
        source.write_bytes(b"audio")

        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.transcribeAudioFileIn(str(source), "xx")

        assert blocker.args[0] == "Unknown language"
        assert not svc._has_active_job()

    def test_import_language_options_lead_with_the_dictation_language(
        self, service, monkeypatch
    ) -> None:
        svc, _, _ = service
        monkeypatch.setattr(svc, "transcription_language", lambda: "sv")
        # Without a language controller only the "same as dictation" row exists.
        assert svc.importLanguageOptions() == [
            {"code": "", "label": "Same as dictation (Svenska)"}
        ]

        class Languages:
            options = [
                {"code": "sv", "name": "Svenska", "available": True},
                {"code": "en", "name": "English", "available": True},
                {"code": "de", "name": "Deutsch", "available": False},
            ]

        svc.set_languages(Languages())  # type: ignore[arg-type]
        assert svc.importLanguageOptions() == [
            {"code": "", "label": "Same as dictation (Svenska)"},
            {"code": "sv", "label": "Svenska"},
            {"code": "en", "label": "English"},
        ]
        monkeypatch.setattr(svc, "transcription_language", lambda: "auto")
        assert svc.importLanguageOptions()[0]["label"] == "Same as dictation (Auto)"

    def test_audio_file_import_requires_existing_file(self, service, tmp_path, qtbot) -> None:
        svc, _, _ = service
        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.transcribeAudioFile(str(tmp_path / "missing.mp3"))
        assert blocker.args[0] == "File not found"

    def test_audio_file_import_requires_ffmpeg(self, service, tmp_path, monkeypatch, qtbot) -> None:
        svc, _, _ = service
        source = tmp_path / "audio.mp3"
        source.write_bytes(b"audio")
        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: None)

        with qtbot.waitSignal(svc.errorOccurred, timeout=5000) as blocker:
            assert svc.transcribeAudioFile(str(source))

        assert "FFmpeg" in blocker.args[0]

    def test_audio_file_import_rejects_busy_state(self, service, tmp_path, qtbot) -> None:
        svc, controller, _ = service
        source = tmp_path / "audio.wav"
        source.write_bytes(b"audio")
        controller.startListening()

        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert not svc.transcribeAudioFile(str(source))

        assert blocker.args[0] == "Viska is busy"

    def test_choose_audio_file_only_picks_the_file(self, service, monkeypatch) -> None:
        # The import dialog decides afterwards: editor text or a meeting transcript.
        svc, controller, _ = service
        opened: list[tuple[str, str]] = []

        def fake_open(title: str, folder: str) -> str:
            opened.append((title, folder))
            return "/recordings/interview.m4a"

        monkeypatch.setattr(svc._audio_file_chooser, "open", fake_open)
        assert svc.chooseAudioFile("file:///recordings", "Import audio file") == (
            "/recordings/interview.m4a"
        )
        assert opened == [("Import audio file", "file:///recordings")]
        assert controller.app_state is AppState.IDLE
        assert svc._active_job is None

    def test_choose_audio_file_refuses_while_busy(self, service, monkeypatch, qtbot) -> None:
        svc, controller, _ = service
        monkeypatch.setattr(
            svc._audio_file_chooser, "open",
            lambda *_: pytest.fail("no chooser while busy"),
        )
        controller.startListening()
        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            assert svc.chooseAudioFile("", "Import audio file") == ""
        assert blocker.args[0] == "Viska is busy"


class TestLongFormChunking:
    def test_long_local_whisper_audio_is_chunked_at_pauses_without_overlap(self) -> None:
        engine = ChunkEchoEngine()
        seen: list[Segment] = []
        rate = dictation_mod.TARGET_RATE
        rng = np.random.default_rng(1)
        audio = (rng.standard_normal(150 * rate) * 0.2).astype(np.float32)
        audio[52 * rate : int(52.5 * rate)] = 0.0  # pause inside the first search window
        audio[105 * rate : int(105.5 * rate)] = 0.0  # pause inside the second one

        result, chunks = dictation_mod._transcribe_with_long_form_chunks(
            engine,
            audio,
            "sv",
            seen.append,
        )

        assert chunks == 3
        assert sum(engine.calls) == audio.size  # no overlap, nothing dropped
        assert all(size <= 60 * rate for size in engine.calls)
        first_cut = engine.calls[0]
        assert 52 * rate <= first_cut <= int(52.5 * rate)
        assert 105 * rate <= first_cut + engine.calls[1] <= int(105.5 * rate)
        assert [segment.text for segment in result.segments] == [
            "early0",
            "keep0",
            "early1",
            "keep1",
            "early2",
            "keep2",
        ]
        assert [segment.text for segment in seen] == [segment.text for segment in result.segments]
        assert result.segments[2].t0_ms == first_cut * 1000 // rate
        assert result.language == "sv"

    def test_short_tail_is_merged_into_the_last_chunk(self) -> None:
        rate = dictation_mod.TARGET_RATE
        rng = np.random.default_rng(2)
        audio = (rng.standard_normal(122 * rate) * 0.2).astype(np.float32)
        audio[59 * rate : int(59.5 * rate)] = 0.0
        audio[118 * rate : int(118.5 * rate)] = 0.0

        bounds = dictation_mod._plan_long_form_chunks(audio)

        assert len(bounds) == 2
        assert bounds[-1][1] == audio.size
        assert bounds[-1][1] - bounds[-1][0] >= 10 * rate

    def test_chunk_plan_without_pauses_stays_within_limit(self) -> None:
        rate = dictation_mod.TARGET_RATE
        audio = np.full(200 * rate, 0.1, dtype=np.float32)

        bounds = dictation_mod._plan_long_form_chunks(audio)

        assert bounds[0][0] == 0 and bounds[-1][1] == audio.size
        tail = dictation_mod.LONG_FORM_MIN_TAIL_SECONDS
        assert all(end - start <= (60 + tail) * rate for start, end in bounds)
        assert all(a[1] == b[0] for a, b in zip(bounds, bounds[1:], strict=False))

    def test_short_local_whisper_audio_uses_single_pass(self) -> None:
        engine = ChunkEchoEngine()
        audio = np.zeros(119 * dictation_mod.TARGET_RATE, dtype=np.float32)

        result, chunks = dictation_mod._transcribe_with_long_form_chunks(
            engine,
            audio,
            "en",
        )

        assert chunks == 1
        assert len(engine.calls) == 1
        assert [segment.text for segment in result.segments] == ["early0", "keep0"]
        assert result.language == "en"

    def test_long_non_whisper_audio_uses_single_pass(self) -> None:
        engine = ChunkEchoEngine()
        engine.id = "cloud"
        audio = np.zeros(180 * dictation_mod.TARGET_RATE, dtype=np.float32)

        result, chunks = dictation_mod._transcribe_with_long_form_chunks(
            engine,
            audio,
            None,
        )

        assert chunks == 1
        assert len(engine.calls) == 1
        assert [segment.text for segment in result.segments] == ["early0", "keep0"]


class TestErrors:
    def test_engine_failure_surfaces_hint(self, service, qtbot) -> None:
        svc, controller, _ = service
        FakeEngine.fail_with = EngineUnavailable("broken", hint="fix it like this")
        svc.startListening()
        with qtbot.waitSignal(svc.errorOccurred, timeout=5000) as blocker:
            svc.stopListening()
        assert blocker.args == ["broken", "fix it like this"]
        assert controller.app_state is AppState.ERROR

    def test_no_model_blocks_start(self, qapp, tmp_path, monkeypatch, qtbot) -> None:
        monkeypatch.setattr(dictation_mod, "select_model", lambda *a, **kw: None)
        settings = SettingsService(tmp_path / "config.json")
        controller = AppController()
        svc = DictationService(controller, settings)
        with qtbot.waitSignal(svc.errorOccurred, timeout=1000) as blocker:
            svc.startListening()
        assert "model" in blocker.args[0].lower()
        assert controller.app_state is AppState.ERROR
        assert svc.modelName == ""


class TestOutput:
    def test_raw_transcript_is_not_copied_before_finalization(self, service, qtbot) -> None:
        svc, controller, settings = service
        settings.autoCopy = True
        QGuiApplication.clipboard().setText("existing clipboard")
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert QGuiApplication.clipboard().text() == "existing clipboard"

    def test_raw_transcript_does_not_notify_before_finalization(self, service, qtbot) -> None:
        svc, controller, settings = service
        received: list[tuple[str, str]] = []
        svc.notifier = lambda title, body: received.append((title, body))
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert received == []

    def test_model_name_property(self, service) -> None:
        svc, _, _ = service
        assert svc.modelName == "Fake Model"


class FakeAppProbe(QObject):
    detected = Signal(int, str)

    def __init__(self, app: str = "") -> None:
        super().__init__()
        self.app = app
        self.request_id = 0

    def request(self) -> int:
        self.request_id += 1
        if self.app:
            self.detected.emit(self.request_id, self.app)
        return self.request_id


def test_recording_app_mode_host_prompt_and_late_detection(service) -> None:
    from viska.core.proofread.base import load_style_hint

    svc, controller, settings = service
    probe = FakeAppProbe("Slack")
    svc.app_probe.detected.disconnect(svc._on_app_detected)
    svc.app_probe = probe
    probe.detected.connect(svc._on_app_detected)
    settings.addAppMode("slack")
    settings.proofreadLevel = "intuitive"
    settings.engine = "remote-host"
    settings.remoteProofreadWhere = "host"
    settings.proofreadAuto = True
    svc._start_listening(None)
    assert svc.app_for_recording() == "Slack"
    assert svc.lastAppId == "Slack"
    assert svc._recording_host_prompt.endswith(load_style_hint("chat", "sv"))
    assert svc._recording_host_proofreads is True
    svc.cancel()
    settings.setAppModeStyle(0, "off")
    probe.app = ""
    svc._start_listening(None)
    assert svc.app_for_recording() == ""
    assert svc._recording_host_proofreads is True
    probe.detected.emit(probe.request_id, "Slack")
    assert svc.app_for_recording() == "Slack"
    assert svc._recording_host_proofreads is False
    svc.cancel()


def test_app_probe_stale_result_cannot_change_next_recording(service) -> None:
    svc, _, settings = service
    probe = FakeAppProbe()
    svc.app_probe.detected.disconnect(svc._on_app_detected)
    svc.app_probe = probe
    probe.detected.connect(svc._on_app_detected)
    settings.addAppMode("slack")
    svc._start_listening(None)
    first_request = probe.request_id
    svc.cancel()
    svc._start_listening(None)
    probe.detected.emit(first_request, "Slack")
    assert svc.app_for_recording() == ""
    probe.detected.emit(probe.request_id, "Outlook")
    assert svc.app_for_recording() == "Outlook"
    svc.cancel()


def test_app_probe_ignores_result_after_context_snapshot(service) -> None:
    svc, _, settings = service
    probe = FakeAppProbe()
    svc.app_probe.detected.disconnect(svc._on_app_detected)
    svc.app_probe = probe
    probe.detected.connect(svc._on_app_detected)
    settings.addAppMode("slack")
    svc._start_listening(None)
    svc._recording_context_captured = True
    probe.detected.emit(probe.request_id, "Slack")
    assert svc.app_for_recording() == ""
    svc.cancel()


class TestCancelTranscription:
    @staticmethod
    def _gated_engine(monkeypatch, texts):
        """FakeEngine whose transcribe() blocks until released; returns (state, started)."""
        started = threading.Event()
        release = threading.Event()
        calls: list[int] = []

        def transcribe(self, audio, language=None, on_segment=None):
            calls.append(int(audio.size))
            started.set()
            assert release.wait(5)
            text = texts[min(len(calls), len(texts)) - 1]
            return TranscribeResult(segments=[Segment(text, 0, 500)])

        monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
        return calls, started, release

    @staticmethod
    def _import(svc, tmp_path, monkeypatch, seconds=2):
        source = tmp_path / "talk.wav"
        source.write_bytes(b"audio")
        audio = np.zeros(seconds * 16_000, dtype=np.float32)
        monkeypatch.setattr(svc, "_decode_audio_file", lambda path, cancelled=None: audio)
        return source

    def test_cancel_discards_result_goes_idle_and_logs(
        self, service, tmp_path, monkeypatch, qtbot, caplog
    ) -> None:
        svc, controller, _ = service
        _, started, release = self._gated_engine(monkeypatch, ["lost"])
        source = self._import(svc, tmp_path, monkeypatch)
        texts: list[str] = []
        errors: list[str] = []
        aborted: list[bool] = []
        svc.finalText.connect(texts.append)
        svc.errorOccurred.connect(lambda message, hint: errors.append(message))
        svc.deliveryAborted.connect(aborted.append)
        assert svc.transcribeAudioFile(str(source))
        assert started.wait(2)
        assert svc.canCancelTranscription
        worker = svc._worker
        with caplog.at_level(logging.INFO, logger="viska.dictation"), qtbot.waitSignal(
            svc.canCancelTranscriptionChanged, timeout=1000
        ):
            svc.cancelTranscription()
        assert controller.app_state is AppState.IDLE
        assert not svc.canCancelTranscription
        assert aborted == [False]
        release.set()
        worker.join(5)
        qtbot.wait(100)
        assert texts == [] and errors == []
        assert controller.app_state is AppState.IDLE
        cancelled = [
            r.getMessage() for r in caplog.records if "transcription_cancelled" in r.getMessage()
        ]
        assert len(cancelled) == 1 and cancelled[0].startswith("transcription_cancelled job=")
        assert "seconds_done=" in cancelled[0] and "lost" not in cancelled[0]

    def test_cancel_between_long_form_chunks_skips_remaining_chunks(
        self, service, tmp_path, monkeypatch, qtbot
    ) -> None:
        svc, controller, _ = service
        calls, started, release = self._gated_engine(monkeypatch, ["chunk"])
        source = self._import(svc, tmp_path, monkeypatch, seconds=150)  # three chunks
        errors: list[str] = []
        svc.errorOccurred.connect(lambda message, hint: errors.append(message))
        assert svc.transcribeAudioFile(str(source))
        assert started.wait(2)
        worker = svc._worker
        svc.cancelTranscription()
        release.set()
        worker.join(5)
        assert not worker.is_alive()
        assert len(calls) == 1  # the other chunks never reached the engine
        assert errors == []
        assert controller.app_state is AppState.IDLE

    def test_new_job_right_after_cancel_delivers_only_its_own_text(
        self, service, tmp_path, monkeypatch, qtbot
    ) -> None:
        svc, controller, _ = service
        calls, started, release = self._gated_engine(monkeypatch, ["old", "new"])
        source = self._import(svc, tmp_path, monkeypatch)
        texts: list[str] = []
        svc.finalText.connect(texts.append)
        assert svc.transcribeAudioFile(str(source))
        assert started.wait(2)
        old_worker = svc._worker
        svc.cancelTranscription()
        assert svc.transcribeAudioFile(str(source))  # queues on the inference lock
        assert controller.app_state is AppState.TRANSCRIBING
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            release.set()
        old_worker.join(5)
        qtbot.wait(100)
        assert texts == ["new"]
        assert controller.app_state is AppState.IDLE

    def test_cancel_with_nothing_running_does_nothing(self, service, caplog) -> None:
        svc, controller, _ = service
        aborted: list[bool] = []
        svc.deliveryAborted.connect(aborted.append)
        with caplog.at_level(logging.INFO, logger="viska.dictation"):
            svc.cancelTranscription()
        assert controller.app_state is AppState.IDLE
        assert aborted == []
        assert not svc.canCancelTranscription
        assert not [r for r in caplog.records if "transcription_cancelled" in r.getMessage()]
        controller.startListening()  # recording is cancelled by cancel(), not by this slot
        svc.cancelTranscription()
        assert controller.app_state is AppState.LISTENING

    def test_cancel_stops_the_ffmpeg_decode(self, service, tmp_path, qtbot) -> None:
        svc, controller, _ = service
        entered = threading.Event()
        observed: list[bool] = []

        def decode(path, cancelled=None):
            entered.set()
            assert cancelled is not None
            for _ in range(200):
                if cancelled():
                    observed.append(True)
                    raise dictation_mod._JobCancelled
                threading.Event().wait(0.01)
            raise AssertionError("decode was never cancelled")

        svc._decode_audio_file = decode
        source = tmp_path / "talk.wav"
        source.write_bytes(b"audio")
        errors: list[str] = []
        svc.errorOccurred.connect(lambda message, hint: errors.append(message))
        assert svc.transcribeAudioFile(str(source))
        assert entered.wait(2)
        worker = svc._worker
        svc.cancelTranscription()
        worker.join(5)
        assert observed == [True]
        qtbot.wait(100)
        assert errors == []
        assert controller.app_state is AppState.IDLE


class TestCommandLanguage:
    """Spoken commands follow the recording's dictation language, frozen per recording."""

    def _finish(self, svc, qtbot):
        with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000) as received:
            svc.stopListening()
        return received.args[3]

    @pytest.mark.parametrize(("active", "expected"), [
        ("sv", "sv"), ("en", "en"), ("de", ""), ("pt", ""), ("fr", ""), ("es", ""),
    ])
    def test_explicit_language_is_frozen_for_the_recording(
        self, service, qtbot, active, expected
    ) -> None:
        svc, _, settings = service
        settings.activeLanguage = active
        svc.startListening()
        assert self._finish(svc, qtbot) == expected

    def test_language_switch_during_processing_does_not_change_the_recording(
        self, service, qtbot, monkeypatch
    ) -> None:
        svc, _, settings = service
        settings.activeLanguage = "en"
        svc.startListening()
        original = FakeEngine.transcribe

        def transcribe(self, audio, language=None, on_segment=None):
            settings.activeLanguage = "de"  # the user switches while processing
            return original(self, audio, language, on_segment)

        monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
        assert self._finish(svc, qtbot) == "en"

    def test_language_switch_during_recording_leaves_commands_off(
        self, service, qtbot
    ) -> None:
        svc, _, settings = service
        settings.activeLanguage = "en"
        svc.startListening()
        settings.activeLanguage = "sv"  # transcribed as sv, started as en: ambiguous
        assert self._finish(svc, qtbot) == ""

    @pytest.mark.parametrize(("reported", "expected"), [
        ("en", "en"), ("sv", "sv"), ("de", ""), (None, ""), ("", ""),
    ])
    def test_automatic_detection_uses_the_reported_language(
        self, service, qtbot, monkeypatch, reported, expected
    ) -> None:
        svc, _, settings = service
        settings.activeLanguage = "auto"
        monkeypatch.setattr(
            FakeEngine, "transcribe",
            lambda self, audio, language=None, on_segment=None: TranscribeResult(
                segments=list(FakeEngine.transcript), language=reported),
        )
        svc.startListening()
        assert self._finish(svc, qtbot) == expected

    def test_automatic_without_a_report_never_gets_commands(self, service, qtbot) -> None:
        svc, _, settings = service
        settings.activeLanguage = "auto"
        svc.startListening()
        assert self._finish(svc, qtbot) == ""
