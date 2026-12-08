"""Long-form chunking for Whisper and Cohere engines, shared by dictation and the host server.

Qt-free helpers: audio longer than two minutes is decoded in bounded chunks cut at
pauses, so latency and memory stay predictable. The inference lock is taken per chunk.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Any

from viska.core.audio import TARGET_RATE
from viska.core.engines.base import Segment, SegmentCallback, TranscribeResult, Word

LONG_FORM_THRESHOLD_SECONDS = 120
LONG_FORM_CHUNK_SECONDS = 60
# Chunk boundaries are placed in the quietest window of the last part of each
# chunk. Cutting inside a pause, without overlap, avoids the duplicated or
# half-heard words that fixed-length overlapping chunks produced at seams.
LONG_FORM_CUT_SEARCH_SECONDS = 15
LONG_FORM_CUT_WINDOW_MS = 300
LONG_FORM_CUT_HOP_MS = 20
LONG_FORM_MIN_TAIL_SECONDS = 10


def _transcribe_with_long_form_chunks(
    engine: Any,
    audio: Any,
    language: str | None,
    on_segment: SegmentCallback | None = None,
    emit_preview: Callable[[bool], None] | None = None,
    inference: Callable[[], AbstractContextManager[Any]] = nullcontext,
    transcribe_kwargs: dict[str, Any] | None = None,
) -> tuple[TranscribeResult, int]:
    """Transcribe long local Whisper audio in bounded chunks split at pauses.

    whisper.cpp and faster-whisper both become noticeably slower and more memory
    hungry on multi-minute inputs because they decode a growing context. Keeping
    chunks bounded gives predictable latency while preserving the existing path
    for short utterances and engines that manage chunking themselves.
    """
    if not _should_chunk(engine, audio):
        with inference():
            return engine.transcribe(audio, language=language, on_segment=on_segment,
                                     **(transcribe_kwargs or {})), 1

    accepted_segments: list[Segment] = []
    detected_language: str | None = None
    bounds = _plan_long_form_chunks(audio)

    for start, end in bounds:
        chunk = audio[start:end]
        offset_ms = int(start * 1000 / TARGET_RATE)
        chunk_segments: list[Segment] = []

        def on_chunk_segment(
            segment: Segment,
            *,
            current_offset_ms: int = offset_ms,
            current_chunk_segments: list[Segment] = chunk_segments,
        ) -> None:
            adjusted = _offset_segment(segment, current_offset_ms)
            accepted_segments.append(adjusted)
            current_chunk_segments.append(adjusted)
            if on_segment is not None:
                on_segment(adjusted)

        # The inference lock is held per chunk, so a higher-priority request
        # can run between chunks of a long recording.
        with inference():
            result = engine.transcribe(
                chunk,
                language=language,
                on_segment=on_chunk_segment if on_segment is not None else None,
            )
        detected_language = detected_language or result.language
        if on_segment is None:
            for segment in result.segments:
                adjusted = _offset_segment(segment, offset_ms)
                accepted_segments.append(adjusted)
                chunk_segments.append(adjusted)
        if emit_preview is not None and chunk_segments:
            emit_preview(True)
    chunk_count = len(bounds)

    result_language = None if language in (None, "", "auto") else language
    return (
        TranscribeResult(segments=accepted_segments, language=result_language or detected_language),
        max(chunk_count, 1),
    )


def _should_chunk(engine: Any, audio: Any) -> bool:
    if getattr(engine, "id", "") not in {"whispercpp", "fasterwhisper", "cohere"}:
        return False
    size = int(getattr(audio, "size", 0))
    return size > LONG_FORM_THRESHOLD_SECONDS * TARGET_RATE


def _plan_long_form_chunks(audio: Any) -> list[tuple[int, int]]:
    """Split long audio at pauses into chunks of at most the configured length."""
    import numpy as np

    total = int(audio.size)
    limit = LONG_FORM_CHUNK_SECONDS * TARGET_RATE
    search = LONG_FORM_CUT_SEARCH_SECONDS * TARGET_RATE
    window = LONG_FORM_CUT_WINDOW_MS * TARGET_RATE // 1000
    hop = LONG_FORM_CUT_HOP_MS * TARGET_RATE // 1000
    bounds: list[tuple[int, int]] = []
    start = 0
    while total - start > limit:
        region = np.asarray(audio[start + limit - search : start + limit], dtype=np.float32)
        squared = np.concatenate(([0.0], np.cumsum(region.astype(np.float64) ** 2)))
        offsets = np.arange(0, region.size - window + 1, hop)
        energy = squared[offsets + window] - squared[offsets]
        # Prefer the latest of equally quiet windows so chunks stay long.
        best = int(offsets[len(energy) - 1 - int(np.argmin(energy[::-1]))])
        cut = start + limit - search + best + window // 2
        bounds.append((start, cut))
        start = cut
    if bounds and total - start < LONG_FORM_MIN_TAIL_SECONDS * TARGET_RATE:
        # A few seconds of trailing air alone is exactly what Whisper
        # hallucinates on; the chunk limit is soft, so fold it into the last one.
        bounds[-1] = (bounds[-1][0], total)
    else:
        bounds.append((start, total))
    return bounds


def _offset_segment(segment: Segment, offset_ms: int) -> Segment:
    return Segment(
        segment.text,
        segment.t0_ms + offset_ms,
        segment.t1_ms + offset_ms,
        tuple(Word(w.text, w.t0_ms + offset_ms, w.t1_ms + offset_ms) for w in segment.words),
    )

