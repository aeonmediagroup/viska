"""Deterministic, non-overlapping pause cuts for live 16 kHz audio."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from viska.core.vad import FRAME_SAMPLES, VadBackend, create_vad

RATE = 16_000


@dataclass(frozen=True)
class Cut:
    audio: np.ndarray
    end: int  # absolute sample offset
    reset_prompt: bool = False
    prompt: str = ""


class ProgressiveSegmenter:
    """Feed chunks on one thread; injectable stateful detector enables synthetic tests."""

    def __init__(self, vad: VadBackend | None = None,
                 factory: Callable[[], VadBackend] = create_vad) -> None:
        self._vad = vad if vad is not None else factory()
        self._audio = np.zeros(0, np.float32)
        self._start = 0
        self._checked = 0
        self._since_check = 0
        self._speech: list[tuple[int, int, bool]] = []
        self._vad.reset()
        self._prompt = ""

    @property
    def offset(self) -> int:
        return self._start

    def set_previous_text(self, text: str) -> None:
        self._prompt = text[-200:]

    def feed(self, chunk: np.ndarray) -> list[Cut]:
        if chunk.dtype == np.int16:
            chunk = chunk.astype(np.float32) / 32768.0
        self._audio = np.concatenate((self._audio, chunk.astype(np.float32, copy=False)))
        self._since_check += len(chunk)
        cuts: list[Cut] = []
        while True:
            if self._since_check >= 2 * RATE or len(self._audio) >= 30 * RATE:
                # Process only new frames: Silero keeps its state between calls.
                limit = len(self._audio) // FRAME_SAMPLES * FRAME_SAMPLES
                for i in range(self._checked, limit, FRAME_SAMPLES):
                    speech = self._vad.prob(self._audio[i:i + FRAME_SAMPLES]) >= 0.5
                    self._speech.append((i, i + FRAME_SAMPLES, speech))
                self._checked = limit
                self._since_check = 0
            if len(self._audio) < 15 * RATE:
                break
            silences: list[tuple[int, int]] = []
            for start, end, speech in self._speech:
                if speech:
                    continue
                if silences and silences[-1][1] == start:
                    silences[-1] = (silences[-1][0], end)
                else:
                    silences.append((start, end))
            # A pause can start before 15 s; cut at the end once at least
            # 600 ms of silence has been observed.
            chosen: tuple[int, bool] | None = None
            for start, end in silences:
                if end >= 15 * RATE and end - start >= int(.6 * RATE):
                    cut = min(end, 30 * RATE)
                    if cut >= 15 * RATE and (end < len(self._audio)
                                              or end - start >= 3 * RATE):
                        chosen = (cut, end - start >= 3 * RATE)
                        break
            if len(self._audio) >= 30 * RATE and chosen is None:
                window = [(max(s, 20 * RATE), min(e, 30 * RATE), e - s)
                          for s, e in silences if e > 20 * RATE and s < 30 * RATE]
                best = max(window, key=lambda row: row[1] - row[0], default=None)
                chosen = (best[1], best[2] >= 3 * RATE) if best else (30 * RATE, False)
            if chosen is None:
                break
            at, reset = chosen
            cuts.append(Cut(self._audio[:at].copy(), self._start + at, reset,
                            "" if reset else self._prompt))
            self._audio = self._audio[at:]
            self._since_check = len(self._audio) - max(0, self._checked - at)
            self._start += at
            self._checked = max(0, self._checked - at)
            self._speech = [(s - at, e - at, active) for s, e, active in self._speech
                            if s >= at]
        return cuts

    def tail(self) -> np.ndarray:
        return self._audio.copy()


def initial_prompt(previous: str, reset: bool = False) -> str:
    return "" if reset else previous[-200:]
