"""Words in segments and long-form chunking for Cohere."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from viska.core.engines.base import (
    Segment,
    TranscribeResult,
    Word,
    drop_edge_hallucinations,
)
from viska.core.engines.longform import (
    _offset_segment,
    _should_chunk,
    _transcribe_with_long_form_chunks,
)

BIG = "cohere-transcribe-2-q8_0"
NANO = "cohere-transcribe-2-nano-q8_0"
NO_USER_CATALOG = Path("/nonexistent/models.user.json")


# -- words in segments ------------------------------------------------------------------


class TestWords:
    def test_positional_construction_still_works(self) -> None:
        segment = Segment("hej", 0, 500)
        assert segment.words == ()
        assert Segment("hej", 0, 500, (Word("hej", 0, 500),)).words[0].t1_ms == 500

    def test_edge_filter_clears_words_only_for_changed_text(self) -> None:
        words = (Word("Vi", 0, 100), Word("ses", 100, 300))
        untouched = Segment("Vi ses.", 0, 300, words)
        glued = Segment("Vi ses vid lunch. Uppdrag granskning.", 1000, 3000, words)
        kept = drop_edge_hallucinations([untouched, glued])
        assert kept[0].words == words  # first segment unchanged
        assert kept[1].text == "Vi ses vid lunch." and kept[1].words == ()

    def test_unchanged_list_is_returned_as_is(self) -> None:
        segments = [Segment("Hej.", 0, 100, (Word("Hej", 0, 100),))]
        assert drop_edge_hallucinations(segments) is segments

    def test_offsets_move_words_too(self) -> None:
        moved = _offset_segment(Segment("a b", 100, 900, (Word("a", 100, 400),
                                                           Word("b", 500, 900))), 60_000)
        assert (moved.t0_ms, moved.t1_ms) == (60_100, 60_900)
        assert moved.words == (Word("a", 60_100, 60_400), Word("b", 60_500, 60_900))


class WordEngine:
    id = "cohere"

    def __init__(self) -> None:
        self.initial_prompt = ""
        self.calls: list[int] = []

    def transcribe(self, audio: Any, language: Any = None, on_segment: Any = None
                   ) -> TranscribeResult:
        self.calls.append(len(audio))
        segment = Segment("word", 100, 600, (Word("word", 100, 600),))
        if on_segment is not None:
            on_segment(segment)
        return TranscribeResult([segment], language=language)


class TestLongForm:
    def test_cohere_is_chunked_and_words_are_offset(self) -> None:
        engine = WordEngine()
        audio = np.zeros(16_000 * 150, dtype=np.float32)
        assert _should_chunk(engine, audio)
        result, chunks = _transcribe_with_long_form_chunks(engine, audio, "en")
        assert chunks == len(engine.calls) >= 2
        assert sum(engine.calls) == audio.size
        first, second = result.segments[0], result.segments[1]
        assert first.words == (Word("word", 100, 600),)
        assert second.t0_ms > 100 and second.words[0].t0_ms == second.t0_ms
        assert second.words[0].t1_ms == second.t1_ms
        assert engine.initial_prompt == ""  # long-form never prompts Cohere

    def test_streaming_callback_gets_offset_words(self) -> None:
        engine = WordEngine()
        seen: list[Segment] = []
        _transcribe_with_long_form_chunks(
            engine, np.zeros(16_000 * 150, dtype=np.float32), "en", on_segment=seen.append)
        assert len(seen) == len(engine.calls)
        assert seen[-1].words[0].t0_ms == seen[-1].t0_ms > 100

    def test_short_audio_goes_straight_through(self) -> None:
        engine = WordEngine()
        _transcribe_with_long_form_chunks(engine, np.zeros(16_000 * 30, np.float32), "en")
        assert engine.calls == [16_000 * 30]
