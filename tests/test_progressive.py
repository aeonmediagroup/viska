"""Synthetic 16 kHz pause segmentation without ONNX or a microphone."""

import numpy as np

from viska.core.progressive import RATE, ProgressiveSegmenter, initial_prompt
from viska.core.vad import AmplitudeVad


def tone(seconds: float, value: float = .5) -> np.ndarray:
    return np.full(int(RATE * seconds), value, np.float32)


def test_first_pause_and_nonoverlapping_tail():
    segmenter = ProgressiveSegmenter(AmplitudeVad())
    assert segmenter.feed(tone(15)) == []
    cuts = segmenter.feed(tone(2, 0))
    assert len(cuts) == 1
    assert 15 * RATE <= cuts[0].end <= 17 * RATE
    assert cuts[0].audio.size + segmenter.tail().size == 17 * RATE
    assert cuts[0].reset_prompt is False


def test_hard_cut_and_int16():
    segmenter = ProgressiveSegmenter(AmplitudeVad())
    cuts = segmenter.feed(np.ones(32 * RATE, dtype=np.int16) * 8192)
    assert cuts[0].end == 30 * RATE
    assert cuts[0].audio.size + segmenter.tail().size == 32 * RATE


def test_long_silence_resets_prompt():
    segmenter = ProgressiveSegmenter(AmplitudeVad())
    cuts = segmenter.feed(np.concatenate([tone(14), tone(4, 0), tone(1)]))
    assert cuts and cuts[0].reset_prompt
    assert initial_prompt("x" * 300) == "x" * 200
    assert initial_prompt("secret", reset=True) == ""


def test_no_audio_overlap_after_multiple_cuts():
    segmenter = ProgressiveSegmenter(AmplitudeVad())
    audio = np.concatenate([tone(16), tone(1, 0), tone(17), tone(1, 0), tone(4)])
    cuts = []
    for part in np.array_split(audio, 39):
        cuts.extend(segmenter.feed(part))
    recovered = np.concatenate([*(cut.audio for cut in cuts), segmenter.tail()])
    np.testing.assert_array_equal(recovered, audio)
    assert all(a.end < b.end for a, b in zip(cuts, cuts[1:], strict=False))


def test_injected_vad_is_reused_across_checks():
    class CountingVad(AmplitudeVad):
        resets = 0
        calls = 0

        def reset(self):
            self.resets += 1

        def prob(self, frame):
            self.calls += 1
            return super().prob(frame)

    vad = CountingVad()
    segmenter = ProgressiveSegmenter(vad)
    segmenter.feed(tone(1))
    assert vad.calls == 0
    segmenter.feed(tone(2))
    assert vad.calls > 0 and vad.resets == 1
    segmenter.feed(tone(2))
    assert vad.resets == 1


def test_longest_silence_at_thirty_seconds():
    segmenter = ProgressiveSegmenter(AmplitudeVad())
    # Both pauses are shorter than 600 ms. The longer one near 25 s wins.
    audio = np.concatenate([tone(21), tone(.3, 0), tone(4), tone(.5, 0),
                            tone(4.2)])
    cuts = segmenter.feed(audio)
    assert len(cuts) == 1
    assert 25 * RATE < cuts[0].end < 27 * RATE
    assert cuts[0].audio.size + segmenter.tail().size == audio.size
