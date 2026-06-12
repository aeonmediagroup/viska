"""whisper.cpp engine via pywhispercpp — the default local engine (D2)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np

from viska.core.engines.base import (
    EngineNotLoaded,
    EngineUnavailable,
    Segment,
    SegmentCallback,
    STTEngine,
    TranscribeResult,
)


def default_threads() -> int:
    return max(1, (os.cpu_count() or 4) - 1)


class WhisperCppEngine(STTEngine):
    id = "whispercpp"
    name = "whisper.cpp"

    def __init__(self, model_path: Path, threads: int = 0) -> None:
        self._model_path = model_path
        self._threads = threads if threads > 0 else default_threads()
        self._model: Any = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        if self._model is not None:
            return
        if not self._model_path.exists():
            raise EngineUnavailable(
                f"model file missing: {self._model_path}",
                hint="Download the model from the Models page first.",
            )
        try:
            from pywhispercpp.model import Model
        except ImportError as exc:
            raise EngineUnavailable(
                f"pywhispercpp is not installed: {exc}",
                hint='Install the local STT extra: pip install "viska[stt]"',
            ) from exc
        self._model = Model(
            str(self._model_path),
            n_threads=self._threads,
            print_realtime=False,
            print_progress=False,
            redirect_whispercpp_logs_to=None,
        )

    def unload(self) -> None:
        self._model = None  # whisper context frees with the wrapper

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        if self._model is None:
            raise EngineNotLoaded("call load() first")
        lang = language if language and language != "auto" else "auto"

        def forward(raw_segment: Any) -> None:
            if on_segment is not None:
                on_segment(_to_segment(raw_segment))

        raw = self._model.transcribe(
            audio.astype(np.float32, copy=False),
            language=lang,
            new_segment_callback=forward if on_segment else None,
        )
        segments = [_to_segment(s) for s in raw]
        return TranscribeResult(segments=segments, language=None if lang == "auto" else lang)


def _to_segment(raw: Any) -> Segment:
    # pywhispercpp timestamps are centiseconds.
    return Segment(text=str(raw.text).strip(), t0_ms=int(raw.t0) * 10, t1_ms=int(raw.t1) * 10)
