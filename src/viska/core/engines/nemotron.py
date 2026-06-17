"""Nemotron-3.5-ASR engine via sherpa-onnx — streaming local ASR (S5-9).

Streaming FastConformer-RNNT (38 language-locales incl. Swedish, native
punctuation). Runs on CPU via the sherpa-onnx wheel — no NVIDIA GPU or
Riva container required. Install with the [nemotron] extra.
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

# Chunk size in ms — 560 ms is the shipped default (latency/accuracy trade-off).
DEFAULT_CHUNK_MS = 560
SAMPLE_RATE = 16_000


class NemotronAsrEngine(STTEngine):
    id = "nemotron"
    name = "Nemotron 3.5 ASR"

    def __init__(self, model_path: Path, threads: int = 0, chunk_ms: int = 0) -> None:
        self._model_path = model_path
        self._threads = threads if threads > 0 else 4
        self._chunk_ms = chunk_ms if chunk_ms > 0 else DEFAULT_CHUNK_MS
        self._recognizer: Any = None

    @property
    def is_loaded(self) -> bool:
        return self._recognizer is not None

    def load(self) -> None:
        if self._recognizer is not None:
            return
        try:
            from sherpa_onnx import OnlineRecognizer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise EngineUnavailable(
                f"sherpa-onnx is not installed: {exc}",
                hint='Install the Nemotron extra: pip install "viska[nemotron]"',
            ) from exc
        encoder = self._model_path / "encoder.int8.onnx"
        decoder = self._model_path / "decoder.int8.onnx"
        joiner = self._model_path / "joiner.int8.onnx"
        tokens = self._model_path / "tokens.txt"
        missing = [p.name for p in (encoder, decoder, joiner, tokens) if not p.exists()]
        if missing:
            raise EngineUnavailable(
                f"model files missing: {', '.join(missing)}",
                hint="Re-download the model from the Models page.",
            )
        self._recognizer = OnlineRecognizer.from_transducer(
            tokens=str(tokens),
            encoder=str(encoder),
            decoder=str(decoder),
            joiner=str(joiner),
            num_threads=self._threads,
            model_type="nemotron",
            enable_endpoint_detection=True,
            rule1_min_trailing_silence=2.4,
            rule2_min_trailing_silence=1.2,
            rule3_min_utterance_length=20.0,
            provider="cpu",
            debug=False,
        )

    def unload(self) -> None:
        self._recognizer = None  # ONNX sessions free with GC

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        if self._recognizer is None:
            raise EngineNotLoaded("call load() first")
        # "auto"/None/"" → auto-detect; a locale like "sv-SE"/"en-US" gates the decoder.
        lang = language or "auto"
        stream = self._recognizer.create_stream()
        # has_option lies for Nemotron (verified 2026-06-17); set_option works.
        stream.set_option("language", lang)

        chunk_size = int(SAMPLE_RATE * self._chunk_ms / 1000)
        last_text = ""
        elapsed_ms = 0
        for i in range(0, len(audio), chunk_size):
            chunk = audio[i : i + chunk_size].astype(np.float32, copy=False)
            stream.accept_waveform(SAMPLE_RATE, chunk)
            while self._recognizer.is_ready(stream):
                self._recognizer.decode_stream(stream)
            text = self._recognizer.get_result(stream)
            if text and text != last_text and on_segment is not None:
                on_segment(Segment(text=text, t0_ms=elapsed_ms, t1_ms=elapsed_ms + self._chunk_ms))
                last_text = text
            elapsed_ms += self._chunk_ms

        # Drain any remaining frames after the last chunk.
        stream.input_finished()
        while self._recognizer.is_ready(stream):
            self._recognizer.decode_stream(stream)
        final_text = self._recognizer.get_result(stream)
        if final_text and final_text != last_text and on_segment is not None:
            on_segment(Segment(text=final_text, t0_ms=elapsed_ms, t1_ms=elapsed_ms))

        result_text = final_text or last_text
        return TranscribeResult(
            segments=[Segment(text=result_text, t0_ms=0, t1_ms=elapsed_ms)] if result_text else [],
            language=None if lang == "auto" else lang,
        )
