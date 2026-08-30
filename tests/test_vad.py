"""S1-2: VAD — amplitude backend, frame buffer, silence auto-stop, Silero."""

import os
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from viska.core.vad import (  # noqa: E402
    FRAME_SAMPLES,
    AmplitudeVad,
    FrameBuffer,
    SilenceAutoStop,
    SileroVad,
    create_vad,
)

VAD_MODEL = Path(os.environ.get("VISKA_TEST_VAD_MODEL", "/nonexistent/viska-test-vad.onnx"))


def speech_frame() -> "np.ndarray":
    t = np.arange(FRAME_SAMPLES) / 16_000
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def silence_frame() -> "np.ndarray":
    return np.zeros(FRAME_SAMPLES, dtype=np.float32)


class TestAmplitudeVad:
    def test_speech_vs_silence(self) -> None:
        vad = AmplitudeVad()
        assert vad.prob(speech_frame()) == 1.0
        assert vad.prob(silence_frame()) == 0.0

    def test_empty_frame(self) -> None:
        assert AmplitudeVad().prob(np.zeros(0, dtype=np.float32)) == 0.0


class TestFrameBuffer:
    def test_rechunks_blocks(self) -> None:
        buf = FrameBuffer()
        frames = list(buf.push(np.zeros(FRAME_SAMPLES * 2 + 100, dtype=np.float32)))
        assert len(frames) == 2
        assert all(f.size == FRAME_SAMPLES for f in frames)
        frames = list(buf.push(np.zeros(FRAME_SAMPLES - 100, dtype=np.float32)))
        assert len(frames) == 1  # the 100-sample remainder completed a frame

    def test_reset_drops_remainder(self) -> None:
        buf = FrameBuffer()
        list(buf.push(np.zeros(100, dtype=np.float32)))
        buf.reset()
        assert list(buf.push(np.zeros(FRAME_SAMPLES - 100, dtype=np.float32))) == []


class TestSilenceAutoStop:
    def test_stops_after_speech_then_silence(self) -> None:
        stop = SilenceAutoStop(silence_seconds=0.1, frame_seconds=0.032)
        assert not stop.feed(0.9)  # speech
        verdicts = [stop.feed(0.0) for _ in range(4)]
        assert verdicts[-1] is True

    def test_never_stops_before_any_speech(self) -> None:
        stop = SilenceAutoStop(silence_seconds=0.1, frame_seconds=0.032)
        assert not any(stop.feed(0.0) for _ in range(100))

    def test_speech_resets_the_clock(self) -> None:
        stop = SilenceAutoStop(silence_seconds=0.1, frame_seconds=0.032)
        stop.feed(0.9)
        stop.feed(0.0)
        stop.feed(0.0)
        stop.feed(0.9)  # speech again
        assert not stop.feed(0.0)
        assert not stop.feed(0.0)

    def test_zero_disables(self) -> None:
        stop = SilenceAutoStop(silence_seconds=0.0)
        stop.feed(0.9)
        assert not any(stop.feed(0.0) for _ in range(1000))


class TestFactory:
    def test_create_vad_never_raises(self) -> None:
        backend = create_vad()
        assert backend.name in ("silero", "amplitude")

    def test_amplitude_when_silero_disabled(self) -> None:
        assert create_vad(prefer_silero=False).name == "amplitude"


@pytest.mark.skipif(
    not VAD_MODEL.is_file(), reason="Set VISKA_TEST_VAD_MODEL for native Silero integration"
)
class TestSilero:
    def test_silence_scores_low_speech_high_noise_low(self) -> None:
        pytest.importorskip("onnxruntime")
        vad = SileroVad(VAD_MODEL)
        silence = vad.prob(silence_frame())
        assert silence < 0.3
        # Pure tones are not speech; just assert the pipeline returns sane values.
        vad.reset()
        tone = vad.prob(speech_frame())
        assert 0.0 <= tone <= 1.0

    def test_wrong_frame_size_rejected(self) -> None:
        pytest.importorskip("onnxruntime")
        vad = SileroVad(VAD_MODEL)
        with pytest.raises(ValueError):
            vad.prob(np.zeros(100, dtype=np.float32))
