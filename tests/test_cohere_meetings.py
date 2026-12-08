"""Word-level speaker assignment and Cohere meetings."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_meeting import await_status, make_service

from viska.core import diarize
from viska.core.engines.base import (
    Segment,
    TranscribeResult,
    Word,
)
from viska.core.engines.manager import Priority

BIG = "cohere-transcribe-2-q8_0"
NANO = "cohere-transcribe-2-nano-q8_0"
NO_USER_CATALOG = Path("/nonexistent/models.user.json")


# -- speakers by word ---------------------------------------------------------------------


class TestAssignSpeakersByWords:
    TURNS = [diarize.Turn(0, 1.1, 1), diarize.Turn(1.1, 4, 2)]

    def test_segment_is_split_at_the_speaker_change(self) -> None:
        words = [(0.0, 0.5, "hello", 1), (0.5, 1.0, "there", 1),
                 (1.2, 1.6, "hi", 1), (1.6, 2.0, "you", 1)]
        assert diarize.assign_speakers_by_words(words, self.TURNS) == [
            (0.0, 1.0, 1, "hello there"),
            (1.2, 2.0, 2, "hi you"),
        ]

    def test_new_segment_index_and_long_gaps_start_a_new_segment(self) -> None:
        turns = [diarize.Turn(0, 20, 1)]
        words = [(0.0, 0.4, "one", 1), (0.5, 0.9, "two", 2),  # other segment
                 (1.9, 2.3, "three", 2),  # gap of exactly 1.0 s: joined
                 (3.4, 3.8, "four", 2)]  # gap of 1.1 s: new segment
        assert diarize.assign_speakers_by_words(words, turns) == [
            (0.0, 0.4, 1, "one"), (0.5, 2.3, 1, "two three"), (3.4, 3.8, 1, "four")]

    def test_chinese_and_japanese_join_without_spaces(self) -> None:
        turns = [diarize.Turn(0, 5, 1)]
        words = [(0.0, 0.3, "你", 1), (0.3, 0.6, "好", 1), (0.6, 1.0, "吗", 1)]
        assert diarize.assign_speakers_by_words(words, turns, "") == [(0.0, 1.0, 1, "你好吗")]
        assert diarize.assign_speakers_by_words(words, turns)[0][3] == "你 好 吗"

    def test_silence_goes_to_the_nearest_turn_and_no_turns_to_speaker_one(self) -> None:
        turns = [diarize.Turn(0, 1, 1), diarize.Turn(5, 6, 2)]
        words = [(1.2, 1.4, "near-one", 1), (4.5, 4.8, "near-two", 2)]
        assert [row[2] for row in diarize.assign_speakers_by_words(words, turns)] == [1, 2]
        assert diarize.assign_speakers_by_words(words, [])[0][2] == 1

    def test_same_rule_as_assign_speakers(self) -> None:
        turns = [diarize.Turn(0, 3, 1), diarize.Turn(4, 8, 2)]
        spans = [(1, 2), (3.2, 3.8), (5, 6), (3.9, 4.1), (9, 10)]
        by_words = diarize.assign_speakers_by_words(
            [(a, b, str(i), i) for i, (a, b) in enumerate(spans)], turns)
        by_segments = diarize.assign_speakers([(a, b, str(i)) for i, (a, b) in enumerate(spans)],
                                              turns)
        assert [row[2] for row in by_words] == [row[2] for row in by_segments]


# -- meetings -----------------------------------------------------------------------------


def _cohere_run(monkeypatch: Any, tmp_path: Path, segments: list[Segment],
                engine_name: str = "cohere", languages: tuple[str, ...] = ("en", "zh")):
    service, settings, manager, path = make_service(monkeypatch, tmp_path)
    model = SimpleNamespace(engine=engine_name, supports_language=lambda code: code in languages)
    service._dictation.current_model = lambda: model
    service._dictation.model_for_language = lambda language: model
    seen_languages: list[str] = []

    def transcribe(audio: Any, language: str) -> TranscribeResult:
        seen_languages.append(language)
        return TranscribeResult(segments=list(segments))

    class Lease:
        priority = Priority.REMOTE
        engine = SimpleNamespace(transcribe=transcribe)

        def inference(self, cancelled: Any = None) -> Any:
            return nullcontext()

        def release(self) -> None:
            pass

    acquired: list[bool] = []
    monkeypatch.setattr(manager, "acquire", lambda *a, **k: acquired.append(True) or Lease())
    monkeypatch.setattr(diarize, "diarize", lambda *a, **k: [diarize.Turn(0, 1.5, 1),
                                                             diarize.Turn(1.5, 5, 2)])
    return service, manager, path, seen_languages, acquired


COHERE_SEGMENTS = [
    Segment("hello there hi you", 0, 2000, (
        Word("hello", 0, 500), Word("there", 500, 1000), Word("hi", 1700, 1800),
        Word("you", 1800, 2000))),
]


class TestMeetings:
    def test_cohere_meeting_splits_segments_at_speaker_changes(
        self, monkeypatch: Any, qtbot: Any, tmp_path: Path
    ) -> None:
        service, manager, path, languages, _acq = _cohere_run(
            monkeypatch, tmp_path, COHERE_SEGMENTS)
        assert service.start(str(path), 0, True, "en")
        await_status(qtbot, service, "done")
        assert languages == ["en"]
        assert service._segments == [(0.0, 1.0, 1, "hello there"), (1.7, 2.0, 2, "hi you")]
        assert service.speakerCount == 2
        service.shutdown()
        manager.shutdown()

    def test_chinese_words_are_joined_without_spaces(
        self, monkeypatch: Any, qtbot: Any, tmp_path: Path
    ) -> None:
        segments = [Segment("你好吗", 0, 1000, (
            Word("你", 0, 300), Word("好", 300, 600), Word("吗", 600, 1000)))]
        service, manager, path, _lang, _acq = _cohere_run(monkeypatch, tmp_path, segments)
        assert service.start(str(path), 0, True, "zh")
        await_status(qtbot, service, "done")
        assert service._segments == [(0.0, 1.0, 1, "你好吗")]
        service.shutdown()
        manager.shutdown()

    def test_without_identify_the_segments_are_the_engines(
        self, monkeypatch: Any, qtbot: Any, tmp_path: Path
    ) -> None:
        service, manager, path, _lang, _acq = _cohere_run(monkeypatch, tmp_path, COHERE_SEGMENTS)
        monkeypatch.setattr(diarize, "assign_speakers_by_words",
                            lambda *a, **k: pytest.fail("word path used without identify"))
        assert service.start(str(path), 0, False, "en")
        await_status(qtbot, service, "done")
        assert service._segments == [(0.0, 2.0, 0, "hello there hi you")]
        service.shutdown()
        manager.shutdown()

    def test_segment_without_words_stays_whole_in_the_word_path(
        self, monkeypatch: Any, qtbot: Any, tmp_path: Path
    ) -> None:
        segments = [
            Segment("with words", 0, 1000, (Word("with", 0, 500), Word("words", 500, 1000))),
            Segment("edited text", 3000, 4000),  # words dropped by the edge filter
        ]
        service, manager, path, _lang, _acq = _cohere_run(monkeypatch, tmp_path, segments)
        assert service.start(str(path), 0, True, "en")
        await_status(qtbot, service, "done")
        assert service._segments == [(0.0, 1.0, 1, "with words"), (3.0, 4.0, 2, "edited text")]
        service.shutdown()
        manager.shutdown()

    def test_whisper_keeps_the_segment_path(
        self, monkeypatch: Any, qtbot: Any, tmp_path: Path
    ) -> None:
        # A Whisper engine reports no words, so the segment assignment is used unchanged.
        segments = [Segment("hello there hi you", 0, 2000)]
        service, manager, path, _lang, _acq = _cohere_run(
            monkeypatch, tmp_path, segments, engine_name="whispercpp")
        monkeypatch.setattr(diarize, "assign_speakers_by_words",
                            lambda *a, **k: pytest.fail("word path used for Whisper"))
        assert service.start(str(path), 0, True, "en")
        await_status(qtbot, service, "done")
        assert service._segments == [(0.0, 2.0, 1, "hello there hi you")]
        service.shutdown()
        manager.shutdown()

    def test_unsupported_language_fails_before_decoding(
        self, monkeypatch: Any, qtbot: Any, tmp_path: Path
    ) -> None:
        service, manager, path, languages, acquired = _cohere_run(
            monkeypatch, tmp_path, COHERE_SEGMENTS)
        decoded: list[bool] = []
        service._dictation._decode_audio_file = lambda *a: decoded.append(True)
        assert service.start(str(path), 0, True, "sv")
        await_status(qtbot, service, "error")
        assert service.errorText == (
            "The chosen speech model does not support this language. "
            "Choose another language or model."
        )
        assert not decoded and not acquired and not languages
        assert service.start(str(path), 0, True, "auto")
        await_status(qtbot, service, "error")
        service.shutdown()
        manager.shutdown()
