"""STTEngine ABC and shared transcription types.

Engines receive 16 kHz mono float32 audio and return cleaned segments.
Non-speech annotations ([MUSIC], (applause), ♪ …) and whisper control
tokens are stripped centrally so every engine behaves the same.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import numpy as np

_NON_SPEECH = re.compile(
    r"""
    \[[^\]]*\]        # [MUSIC], [_BEG_], [BLANK_AUDIO]
    | \([^)]*\)       # (applause), (skratt)
    | <\|[^|>]*\|>    # <|nospeech|>, <|sv|> control tokens
    | [♪♫]+           # music notes
    """,
    re.VERBOSE,
)


def strip_non_speech(text: str) -> str:
    """Remove non-speech annotations and collapse the leftover whitespace."""
    cleaned = _NON_SPEECH.sub(" ", text)
    return re.sub(r"\s+", " ", cleaned).strip()


_EDGE_PUNCTUATION = " \t\n.,!?…:;\"'«»”“-–—"


@lru_cache(maxsize=1)
def _hallucination_patterns() -> tuple[re.Pattern[str], ...]:
    path = Path(__file__).resolve().parents[2] / "data" / "hallucinations.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8")).get("patterns", [])
    except (OSError, ValueError):
        return ()
    return tuple(re.compile(entry, re.IGNORECASE) for entry in entries)


def is_edge_hallucination(text: str) -> bool:
    """True if a whole segment is a known subtitle/outro line Whisper invents."""
    stripped = strip_non_speech(text).strip(_EDGE_PUNCTUATION)
    if not stripped:
        return False
    return any(pattern.fullmatch(stripped) for pattern in _hallucination_patterns())


def _is_blank(text: str) -> bool:
    return not strip_non_speech(text).strip(_EDGE_PUNCTUATION)


_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")


def strip_edge_sentences(text: str, *, leading: bool) -> str:
    """Drop a known subtitle line Whisper glued onto real text as its first/last sentence."""
    parts = _SENTENCE_BREAK.split(text.strip())
    if len(parts) < 2:
        return text
    index = 0 if leading else -1
    changed = False
    while len(parts) > 1 and is_edge_hallucination(parts[index]):
        parts.pop(index)
        changed = True
    return " ".join(parts) if changed else text


def _with_text(segment: Segment, text: str) -> Segment:
    """The segment with new text; word timings no longer match a changed text."""
    if text == segment.text:
        return segment
    return replace(segment, text=text, words=())


def drop_blank_edges(segments: list[Segment]) -> list[Segment]:
    """Remove blank edge segments such as ``<|nospeech|>``; no phrase is ever matched."""
    start, end = 0, len(segments)
    while start < end and _is_blank(segments[start].text):
        start += 1
    while end > start and _is_blank(segments[end - 1].text):
        end -= 1
    return segments if (start, end) == (0, len(segments)) else list(segments[start:end])


def drop_edge_hallucinations(
    segments: list[Segment], *, leading: bool = True, trailing: bool = True
) -> list[Segment]:
    """Remove known subtitle lines at the very start or end of a transcript.

    Whole edge segments go, and so does a first/last sentence glued onto real
    text ("… vi ses. Uppdrag granskning."). Blank edge segments such as
    ``<|nospeech|>`` are skipped so they cannot shield a line behind them.
    Phrases in the middle of real dictation are never touched. ``leading`` and
    ``trailing`` choose which edge is cleaned; the other edge is left as it is.
    """
    def junk(segment: Segment) -> bool:
        return _is_blank(segment.text) or is_edge_hallucination(segment.text)

    start, end = 0, len(segments)
    while leading and start < end and junk(segments[start]):
        start += 1
    while trailing and end > start and junk(segments[end - 1]):
        end -= 1
    kept = list(segments[start:end])
    if kept and leading:
        kept[0] = _with_text(kept[0], strip_edge_sentences(kept[0].text, leading=True))
    if kept and trailing:
        kept[-1] = _with_text(kept[-1], strip_edge_sentences(kept[-1].text, leading=False))
    if kept == segments:
        return segments
    return kept


@dataclass(frozen=True)
class Word:
    """One word with its time span (ms), for engines that report word timestamps."""

    text: str
    t0_ms: int
    t1_ms: int


@dataclass(frozen=True)
class Segment:
    text: str
    t0_ms: int
    t1_ms: int
    words: tuple[Word, ...] = ()  # empty when the engine has no word timestamps


@dataclass(frozen=True)
class TranscribeResult:
    segments: list[Segment] = field(default_factory=list)
    language: str | None = None
    # A finished text from a remote host: delivered as is, never cleaned like raw ASR text.
    final_text: str | None = None

    @property
    def text(self) -> str:
        if self.final_text is not None:
            return self.final_text
        return strip_non_speech(" ".join(s.text for s in self.segments))


class EngineUnavailable(RuntimeError):
    """The engine cannot run here; `hint` tells the user how to fix it."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class EngineNotLoaded(RuntimeError):
    pass


SegmentCallback = Callable[[Segment], None]


class STTEngine(ABC):
    """Lifecycle: construct cheap → load() heavy → transcribe N times → unload()."""

    id: str = "base"
    name: str = "Base"

    @property
    @abstractmethod
    def is_loaded(self) -> bool: ...

    @abstractmethod
    def load(self) -> None:
        """Load model weights; raises EngineUnavailable with a fix hint."""

    @abstractmethod
    def unload(self) -> None:
        """Free model memory; safe to call when not loaded."""

    @abstractmethod
    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        """Transcribe 16 kHz mono float32 audio.

        language None/"auto" lets the model detect; on_segment streams
        partial segments as they decode (engines that cannot stream call
        it once per final segment).
        """
