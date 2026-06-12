"""S1-1: audio — resampling, level meter, recorder feed path, mic tester."""

import pytest

np = pytest.importorskip("numpy")

from viska.core.audio import (  # noqa: E402
    TARGET_RATE,
    AudioRecorder,
    find_device,
    list_input_devices,
    probe_audio,
    resample,
    rms_level,
    to_mono,
)
from viska.core.mictest import MicTester  # noqa: E402


def sine(seconds: float, rate: int, freq: float = 440.0) -> "np.ndarray":
    t = np.arange(int(seconds * rate)) / rate
    return (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class TestPipeline:
    def test_resample_halves_48k(self) -> None:
        block = sine(0.1, 48_000)
        out = resample(block, 48_000)
        assert out.dtype == np.float32
        assert abs(out.size - 0.1 * TARGET_RATE) <= 1
        assert not np.isnan(out).any()

    def test_resample_noop_at_target_rate(self) -> None:
        block = sine(0.05, TARGET_RATE)
        out = resample(block, TARGET_RATE)
        assert out.size == block.size

    def test_resample_empty(self) -> None:
        assert resample(np.zeros(0, dtype=np.float32), 48_000).size == 0

    def test_to_mono_averages_channels(self) -> None:
        stereo = np.stack([np.ones(100), -np.ones(100)], axis=1).astype(np.float32)
        mono = to_mono(stereo)
        assert mono.shape == (100,)
        assert np.allclose(mono, 0.0)

    def test_rms_level_bounds(self) -> None:
        assert rms_level(np.zeros(1000, dtype=np.float32)) == 0.0
        assert rms_level(np.ones(1000, dtype=np.float32)) == 1.0
        assert 0.0 < rms_level(sine(0.1, TARGET_RATE)) <= 1.0


class TestRecorderFeed:
    def test_feed_accumulates_resampled_utterance(self, qapp, qtbot) -> None:
        rec = AudioRecorder()
        rec._recording = True  # simulate a started stream without hardware
        with qtbot.waitSignal(rec.levelChanged):
            rec.feed(sine(0.1, 48_000), 48_000)
        rec.feed(sine(0.1, 48_000), 48_000)
        with qtbot.waitSignal(rec.stopped) as blocker:
            utterance = rec.stop()
        assert utterance.dtype == np.float32
        assert abs(utterance.size - 0.2 * TARGET_RATE) <= 2
        assert blocker.args[0].size == utterance.size
        assert not rec.is_recording

    def test_stop_without_start_is_safe(self, qapp) -> None:
        assert AudioRecorder().stop().size == 0

    def test_start_with_no_device_errors_gracefully(self, qapp, qtbot, monkeypatch) -> None:
        import viska.core.audio as audio

        monkeypatch.setattr(audio, "find_device", lambda name: None)
        rec = AudioRecorder()
        with qtbot.waitSignal(rec.errorOccurred):
            assert not rec.start()


class TestDeviceQuery:
    def test_probe_returns_status(self) -> None:
        status = probe_audio()
        assert isinstance(status.available, bool)
        assert status.detail

    def test_list_devices_never_raises(self) -> None:
        devices = list_input_devices()
        assert isinstance(devices, list)

    def test_find_device_falls_back_to_default(self) -> None:
        devices = list_input_devices()
        result = find_device("no-such-device-xyz")
        if devices:
            assert result is not None
        else:
            assert result is None


class TestMicTester:
    def test_refresh_populates_status(self, qapp, qtbot) -> None:
        tester = MicTester()
        with qtbot.waitSignal(tester.statusChanged):
            tester.refresh()
        assert tester.status
        assert isinstance(tester.devices, list)

    def test_stop_without_start_is_safe(self, qapp) -> None:
        tester = MicTester()
        tester.stop()
        assert not tester.active
        assert tester.level == 0.0
