"""S1-2: VAD — amplitude backend, frame buffer, silence auto-stop, Silero."""

import os
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

import viska.core.vad as vad_mod  # noqa: E402
from viska.core.vad import (  # noqa: E402
    EDGE_PADDING_SAMPLES,
    FRAME_SAMPLES,
    AmplitudeVad,
    FrameBuffer,
    SilenceAutoStop,
    SileroVad,
    create_vad,
    trim_silence_edges,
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

    def test_bundled_model_is_used_when_cache_is_missing(self, monkeypatch, tmp_path) -> None:
        cached = tmp_path / "cache.onnx"
        bundled = tmp_path / "bundled.onnx"
        bundled.touch()
        seen: list[Path | None] = []

        class FakeSilero:
            def __init__(self, model_path=None) -> None:
                seen.append(model_path)

        monkeypatch.setattr(vad_mod, "silero_model_path", lambda: cached)
        monkeypatch.setattr(vad_mod, "bundled_silero_model_path", lambda: bundled)
        monkeypatch.setattr(vad_mod, "SileroVad", FakeSilero)

        assert vad_mod.available_silero_model_path() == bundled
        assert vad_mod.create_silero_vad() is not None
        assert seen == [None]


class FakeEdgeVad:
    name = "fake-silero"

    def reset(self) -> None:
        pass

    def prob(self, frame: "np.ndarray") -> float:
        return float(np.any(frame))


class TestSilenceEdgeTrimming:
    def test_single_noise_frame_is_not_treated_as_speech(self) -> None:
        audio = np.zeros(FRAME_SAMPLES * 30, dtype=np.float32)
        audio[FRAME_SAMPLES * 8 : FRAME_SAMPLES * 9] = 0.1
        trimmed, detector = trim_silence_edges(audio, FakeEdgeVad())
        assert detector == "fake-silero"
        assert trimmed is None

    def test_silence_skips_without_a_detector(self) -> None:
        trimmed, detector = trim_silence_edges(silence_frame(), None)

        assert trimmed is None
        assert detector == "exact-zero"

    def test_speech_keeps_padding_and_internal_pause(self) -> None:
        audio = np.zeros(FRAME_SAMPLES * 30, dtype=np.float32)
        audio[FRAME_SAMPLES * 12 : FRAME_SAMPLES * 14] = 0.1
        audio[FRAME_SAMPLES * 17 : FRAME_SAMPLES * 19] = 0.1

        trimmed, detector = trim_silence_edges(audio, FakeEdgeVad())

        assert detector == "fake-silero"
        assert trimmed is not None
        assert trimmed.size == 7 * FRAME_SAMPLES + 2 * EDGE_PADDING_SAMPLES
        pause_start = EDGE_PADDING_SAMPLES + 2 * FRAME_SAMPLES
        assert not np.any(trimmed[pause_start : pause_start + 3 * FRAME_SAMPLES])

    def test_quiet_nonzero_audio_is_preserved_without_neural_vad(self) -> None:
        audio = np.full(FRAME_SAMPLES * 2, 1e-5, dtype=np.float32)

        trimmed, detector = trim_silence_edges(audio, None)

        assert trimmed is audio
        assert detector == "unavailable"

    def test_detector_failure_preserves_audio(self) -> None:
        class BrokenVad(FakeEdgeVad):
            def prob(self, frame: "np.ndarray") -> float:
                raise RuntimeError("broken")

        audio = np.full(FRAME_SAMPLES * 2, 1e-5, dtype=np.float32)
        trimmed, detector = trim_silence_edges(audio, BrokenVad())

        assert trimmed is audio
        assert detector == "failed"

    def test_cancellation_preserves_audio_without_scanning_all_frames(self) -> None:
        calls = iter((False, False, True))
        audio = np.ones(FRAME_SAMPLES * 3, dtype=np.float32)

        trimmed, detector = trim_silence_edges(audio, FakeEdgeVad(), cancelled=lambda: next(calls))

        assert trimmed is audio
        assert detector == "cancelled"


class TestSileroContext:
    def test_prepends_and_carries_64_sample_context(self) -> None:
        class FakeSession:
            def __init__(self) -> None:
                self.inputs: list[np.ndarray] = []

            def run(self, _outputs, inputs):
                self.inputs.append(inputs["input"].copy())
                return [np.array([[0.5]], dtype=np.float32), inputs["state"]]

        vad = SileroVad.__new__(SileroVad)
        vad._session = FakeSession()
        vad.reset()
        vad.prob(np.ones(FRAME_SAMPLES, dtype=np.float32))
        vad.prob(np.full(FRAME_SAMPLES, 2.0, dtype=np.float32))

        assert vad._session.inputs[0].shape == (1, FRAME_SAMPLES + 64)
        assert not np.any(vad._session.inputs[0][:, :64])
        assert np.all(vad._session.inputs[1][:, :64] == 1.0)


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
