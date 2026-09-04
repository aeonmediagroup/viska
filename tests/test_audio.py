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


class FakeInputStream:
    def __init__(
        self,
        callback,
        *,
        start_block: "np.ndarray | None" = None,
        start_error: Exception | None = None,
        stop_error: Exception | None = None,
        close_error: Exception | None = None,
    ) -> None:
        self.callback = callback
        self.start_block = start_block
        self.start_error = start_error
        self.stop_error = stop_error
        self.close_error = close_error
        self.stop_calls = 0
        self.close_calls = 0

    def emit(self, block: "np.ndarray") -> None:
        self.callback(block, block.shape[0], None, None)

    def start(self) -> None:
        if self.start_block is not None:
            self.emit(self.start_block)
        if self.start_error is not None:
            raise self.start_error

    def stop(self) -> None:
        self.stop_calls += 1
        if self.stop_error is not None:
            raise self.stop_error

    def close(self) -> None:
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error


class FakeSoundDevice:
    def __init__(self, plans: list[dict[str, object]]) -> None:
        self._plans = iter(plans)
        self.streams: list[FakeInputStream] = []

    def query_devices(self, device: int) -> dict[str, int]:
        assert device == 7
        return {"default_samplerate": TARGET_RATE}

    def InputStream(self, **kwargs) -> FakeInputStream:  # noqa: N802
        stream = FakeInputStream(kwargs["callback"], **next(self._plans))
        self.streams.append(stream)
        return stream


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

    def test_windows_start_failure_adds_troubleshooting_without_claiming_cause(
        self, qapp, qtbot, monkeypatch
    ) -> None:
        import viska.core.audio as audio

        sd = FakeSoundDevice([{"start_error": RuntimeError("PortAudio -9996")}])
        monkeypatch.setattr(audio.sys, "platform", "win32")
        monkeypatch.setattr(audio, "find_device", lambda name: 7)
        monkeypatch.setattr(audio, "_sounddevice", lambda: sd)
        rec = AudioRecorder()

        with qtbot.waitSignal(rec.errorOccurred) as blocker:
            assert not rec.start()

        message = blocker.args[0]
        assert "connected and selected" in message
        assert "Privacy & security > Microphone" in message
        assert "microphone access for desktop apps" in message
        assert "PortAudio -9996" in message
        assert "permission was denied" not in message.lower()

    def test_non_windows_start_failure_keeps_technical_detail(
        self, qapp, qtbot, monkeypatch
    ) -> None:
        import viska.core.audio as audio

        sd = FakeSoundDevice([{"start_error": RuntimeError("PortAudio detail")}])
        monkeypatch.setattr(audio.sys, "platform", "linux")
        monkeypatch.setattr(audio, "find_device", lambda name: 7)
        monkeypatch.setattr(audio, "_sounddevice", lambda: sd)
        rec = AudioRecorder()

        with qtbot.waitSignal(rec.errorOccurred) as blocker:
            assert not rec.start()

        assert blocker.args == ["PortAudio detail"]

    def test_start_keeps_synchronous_initial_callback(self, qapp, monkeypatch) -> None:
        import viska.core.audio as audio

        initial = np.full((4, 1), 0.25, dtype=np.float32)
        sd = FakeSoundDevice([{"start_block": initial}])
        monkeypatch.setattr(audio, "find_device", lambda name: 7)
        monkeypatch.setattr(audio, "_sounddevice", lambda: sd)
        rec = AudioRecorder()

        assert rec.start()
        assert np.array_equal(rec.stop(), initial[:, 0])
        assert sd.streams[0].close_calls == 1

    def test_start_failure_closes_stream_and_stale_callback_is_ignored(
        self, qapp, monkeypatch
    ) -> None:
        import viska.core.audio as audio

        failed_block = np.full((2, 1), 0.25, dtype=np.float32)
        fresh_block = np.full((3, 1), 0.5, dtype=np.float32)
        sd = FakeSoundDevice(
            [
                {"start_block": failed_block, "start_error": RuntimeError("start failed")},
                {"start_block": fresh_block},
            ]
        )
        monkeypatch.setattr(audio, "find_device", lambda name: 7)
        monkeypatch.setattr(audio, "_sounddevice", lambda: sd)
        rec = AudioRecorder()

        assert not rec.start()
        assert sd.streams[0].close_calls == 1
        assert rec.stop().size == 0

        assert rec.start()
        sd.streams[0].emit(np.full((2, 1), 0.75, dtype=np.float32))
        assert np.array_equal(rec.stop(), fresh_block[:, 0])

        sd.streams[1].emit(np.full((2, 1), 1.0, dtype=np.float32))
        assert rec.stop().size == 0

    def test_repeated_start_stop_keeps_utterances_separate(
        self, qapp, monkeypatch
    ) -> None:
        import viska.core.audio as audio

        first_block = np.full((2, 1), 0.25, dtype=np.float32)
        second_block = np.full((3, 1), 0.5, dtype=np.float32)
        sd = FakeSoundDevice([{"start_block": first_block}, {"start_block": second_block}])
        monkeypatch.setattr(audio, "find_device", lambda name: 7)
        monkeypatch.setattr(audio, "_sounddevice", lambda: sd)
        rec = AudioRecorder()

        assert rec.start()
        assert np.array_equal(rec.stop(), first_block[:, 0])
        assert rec.start()
        assert np.array_equal(rec.stop(), second_block[:, 0])
        assert [stream.close_calls for stream in sd.streams] == [1, 1]

    def test_stop_attempts_close_after_stop_error(self, qapp, monkeypatch) -> None:
        import viska.core.audio as audio

        sd = FakeSoundDevice(
            [
                {
                    "stop_error": RuntimeError("stop failed"),
                    "close_error": RuntimeError("close failed"),
                }
            ]
        )
        monkeypatch.setattr(audio, "find_device", lambda name: 7)
        monkeypatch.setattr(audio, "_sounddevice", lambda: sd)
        rec = AudioRecorder()

        assert rec.start()
        assert rec.stop().size == 0
        assert sd.streams[0].stop_calls == 1
        assert sd.streams[0].close_calls == 1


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
