"""S3-5/S3-6: cloud engine selection in dictation + usage dashboard."""

import threading

import httpx
import pytest

np = pytest.importorskip("numpy")

from test_dictation import FakeRecorder  # noqa: E402
from test_secrets import FakeKeyring  # noqa: E402

import viska.core.secrets as secrets_mod  # noqa: E402
from viska.core.dictation import DictationService  # noqa: E402
from viska.core.engines.base import Segment, TranscribeResult  # noqa: E402
from viska.core.settings import SettingsService  # noqa: E402
from viska.core.state import AppController, AppState  # noqa: E402
from viska.core.usage.controller import UsageController  # noqa: E402
from viska.core.usage.currency import CurrencyConverter  # noqa: E402
from viska.core.usage.tracker import UsageTracker  # noqa: E402


class BlockingCloudEngine:
    id = "groq"

    def __init__(self) -> None:
        self.loaded = False
        self.unload_calls = 0
        self.transcribe_started = threading.Event()
        self.transcribe_release = threading.Event()

    def load(self) -> None:
        self.loaded = True

    def unload(self) -> None:
        self.unload_calls += 1
        self.loaded = False

    def transcribe(self, audio, language=None, on_segment=None):
        self.transcribe_started.set()
        self.transcribe_release.wait(timeout=5)
        return TranscribeResult(segments=[Segment("blocked cloud", 0, 1000)], language=language)


@pytest.fixture
def cloud_service(qapp, tmp_path, monkeypatch):
    """Dictation service with engine=groq, fake keyring and mocked HTTP."""
    import keyring.errors as real_errors

    fake = FakeKeyring()
    fake.errors = real_errors
    monkeypatch.setattr(secrets_mod, "keyring", fake, raising=False)
    secrets_mod.set_key("groq", "gsk_test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "moln hej"})

    import viska.core.engines.cloud.compat as compat

    original_init = compat.GroqEngine.__init__

    def patched_init(self, api_key, model=None, transport=None):
        original_init(self, api_key, model, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(compat.GroqEngine, "__init__", patched_init)

    settings = SettingsService(tmp_path / "config.json")
    settings.vadEnabled = False
    settings.engine = "groq"
    settings.usageTrackingEnabled = True
    tracker = UsageTracker(tmp_path / "usage.db")
    controller = AppController()
    svc = DictationService(controller, settings, tracker=tracker)
    svc._recorder = FakeRecorder()
    svc._recorder.levelChanged.connect(svc._set_level)
    svc._recorder.errorOccurred.connect(svc._on_recorder_error)
    yield svc, controller, settings, tracker
    svc.shutdown()
    tracker.close()


class TestCloudDictation:
    def test_cloud_flow_and_usage_recorded(self, cloud_service, qtbot) -> None:
        svc, controller, settings, tracker = cloud_service
        assert svc.isCloud
        assert "Groq" in svc.modelName
        svc.startListening()
        assert controller.app_state is AppState.LISTENING
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            svc.stopListening()
        assert blocker.args == ["moln hej"]
        rows = tracker.daily_summary()
        assert rows and rows[0].provider == "groq"
        assert rows[0].audio_ms == 1000

    def test_missing_key_surfaces_hint(self, cloud_service, qtbot) -> None:
        svc, controller, settings, tracker = cloud_service
        secrets_mod.delete_key("groq")
        svc.startListening()
        with qtbot.waitSignal(svc.errorOccurred, timeout=5000) as blocker:
            svc.stopListening()
        assert "API key" in blocker.args[0] or "API key" in blocker.args[1]
        assert controller.app_state is AppState.ERROR

    def test_tracking_off_records_nothing(self, cloud_service, qtbot) -> None:
        svc, controller, settings, tracker = cloud_service
        settings.usageTrackingEnabled = False
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert tracker.daily_summary() == []

    def test_switch_back_to_local_unloads(self, cloud_service, qtbot) -> None:
        svc, controller, settings, tracker = cloud_service
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert svc._engine is not None
        settings.engine = "local"
        assert svc._engine is None
        assert not svc.isCloud

    def test_dispatched_cloud_file_job_ignores_later_local_selection(
        self, cloud_service, tmp_path, monkeypatch, qtbot
    ) -> None:
        svc, _, settings, _ = cloud_service
        source = tmp_path / "audio.wav"
        source.write_bytes(b"audio")
        decode_started = threading.Event()
        decode_release = threading.Event()
        decoded = np.zeros(16_000, dtype=np.float32)

        def blocked_decode(path, cancelled=None):
            assert path == source
            decode_started.set()
            decode_release.wait(timeout=5)
            return decoded

        monkeypatch.setattr(svc, "_decode_audio_file", blocked_decode)
        assert svc.transcribeAudioFile(str(source))
        assert decode_started.wait(timeout=1)

        settings.engine = "local"
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            decode_release.set()
        assert blocker.args == ["moln hej"]

    def test_cloud_lease_survives_setting_change_during_inference(
        self, cloud_service, monkeypatch, qtbot
    ) -> None:
        svc, _, settings, _ = cloud_service
        engine = BlockingCloudEngine()
        monkeypatch.setattr(svc, "_new_cloud_engine", lambda engine_id: (engine.load() or engine))

        svc.startListening()
        svc.stopListening()
        assert engine.transcribe_started.wait(timeout=1)

        settings.engine = "local"
        assert engine.loaded
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            engine.transcribe_release.set()
        assert blocker.args == ["blocked cloud"]
        qtbot.waitUntil(lambda: not engine.loaded, timeout=1000)
        assert engine.unload_calls == 1


class TestUsageController:
    def test_rows_with_estimates_and_total(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        tracker = UsageTracker(tmp_path / "usage.db")
        # one hour of groq turbo → 40000 µUSD estimated
        tracker.record("groq", "whisper-large-v3-turbo", audio_ms=3_600_000)
        # exact openrouter cost
        tracker.record("openrouter", "m", audio_ms=1000, cost_uusd=500)
        controller = UsageController(
            settings, tracker, converter=CurrencyConverter(tmp_path / "rates.json")
        )
        controller.refresh()
        rows = controller._get_rows()
        assert len(rows) == 2
        groq = next(r for r in rows if r["provider"] == "groq")
        assert groq["exact"] is False
        assert groq["cost"].endswith("USD")
        assert controller.totalText.startswith("≈")  # contains an estimate
        tracker.close()

    def test_purge_clears(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        tracker = UsageTracker(tmp_path / "usage.db")
        tracker.record("local", "m", audio_ms=1000)
        controller = UsageController(
            settings, tracker, converter=CurrencyConverter(tmp_path / "rates.json")
        )
        controller.purge()
        assert controller._get_rows() == []
        tracker.close()
