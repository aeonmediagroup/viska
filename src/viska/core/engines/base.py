"""STTEngine ABC and shared transcription types.

Engines receive 16 kHz mono float32 audio and return cleaned segments.
Non-speech annotations ([MUSIC], (applause), ♪ …) and whisper control
tokens are stripped centrally so every engine behaves the same.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field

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


@dataclass(frozen=True)
class Segment:
    text: str
    t0_ms: int
    t1_ms: int


@dataclass(frozen=True)
class TranscribeResult:
    segments: list[Segment] = field(default_factory=list)
    language: str | None = None

    @property
    def text(self) -> str:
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
