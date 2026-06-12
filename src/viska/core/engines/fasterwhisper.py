"""faster-whisper (CTranslate2) engine — the optional [ct2] extra (S5-1).

Loads a CT2 model directory (multi-file catalog entries). Streams real
per-segment partials since CT2 decoding yields segments lazily.
"""

from __future__ import annotations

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


class FasterWhisperEngine(STTEngine):
    id = "fasterwhisper"
    name = "faster-whisper"

    def __init__(self, model_dir: Path, threads: int = 0) -> None:
        self._model_dir = model_dir
        self._threads = threads
        self._model: Any = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        if self._model is not None:
            return
        if not (self._model_dir / "model.bin").exists():
            raise EngineUnavailable(
                f"CT2 model directory incomplete: {self._model_dir}",
                hint="Download the model from the Models page first.",
            )
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise EngineUnavailable(
                f"faster-whisper is not installed: {exc}",
                hint='Install the CT2 extra: pip install "viska[ct2]"',
            ) from exc
        kwargs: dict[str, Any] = {"device": "cpu", "compute_type": "auto"}
        if self._threads > 0:
            kwargs["cpu_threads"] = self._threads
        self._model = WhisperModel(str(self._model_dir), **kwargs)

    def unload(self) -> None:
        self._model = None

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        if self._model is None:
            raise EngineNotLoaded("call load() first")
        lang = None if language in (None, "", "auto") else language
        raw_segments, info = self._model.transcribe(
            audio.astype(np.float32, copy=False), language=lang, beam_size=5
        )
        segments: list[Segment] = []
        for raw in raw_segments:  # generator: segments arrive as they decode
            segment = Segment(
                text=str(raw.text).strip(),
                t0_ms=int(raw.start * 1000),
                t1_ms=int(raw.end * 1000),
            )
            segments.append(segment)
            if on_segment is not None:
                on_segment(segment)
        detected = getattr(info, "language", None)
        return TranscribeResult(segments=segments, language=lang or detected)
