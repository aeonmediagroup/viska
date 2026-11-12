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

    def __init__(self, model_path: Path, threads: int = 0, device: str = "auto") -> None:
        self._model_path = model_path
        self._threads = threads if threads > 0 else default_threads()
        self._device = device
        self._model: Any = None
        self.initial_prompt = ""
        self.requested_accelerator = device
        self.active_accelerator = "cpu"
        self.accelerator_device = ""
        self.accelerator_driver = ""
        self.accelerator_fallback = ""

    def _resolve_accelerator(self) -> str:
        from viska.core.gpu import resolve_ggml_accelerator

        accelerator, status = resolve_ggml_accelerator(self._device)
        self.accelerator_device = status.device_name
        self.accelerator_driver = status.driver
        if accelerator == "cpu" and self._device not in ("auto", "cpu"):
            self.accelerator_fallback = status.detail or "Requested accelerator is unavailable"
        return accelerator

    def _load_model(self, Model: Any, accelerator: str) -> Any:
        # pywhispercpp 1.4 exposes whisper.cpp context options through this
        # mapping; `n_gpu_layers` is a CLI/C-API option and is not accepted by
        # Model(). The compiled backend determines Metal versus Vulkan.
        return Model(
            str(self._model_path),
            n_threads=self._threads,
            context_params={"use_gpu": accelerator != "cpu", "gpu_device": 0},
            print_realtime=False,
            print_progress=False,
            redirect_whispercpp_logs_to=None,
        )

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
        accelerator = self._resolve_accelerator()
        try:
            self._model = self._load_model(Model, accelerator)
            self.active_accelerator = accelerator
        except Exception as exc:
            if accelerator == "cpu":
                raise EngineUnavailable(
                    f"whisper.cpp failed to load: {exc}",
                    hint="Re-download the model from the Models page.",
                ) from exc
            # Native GPU initialization can fail after detection because a
            # driver was reset or a Vulkan device rejected the model. Exactly
            # one CPU retry keeps dictation available without an init loop.
            self.accelerator_fallback = str(exc)
            try:
                self._model = self._load_model(Model, "cpu")
                self.active_accelerator = "cpu"
            except Exception as cpu_exc:
                raise EngineUnavailable(
                    f"whisper.cpp GPU and CPU fallback failed: {cpu_exc}",
                    hint="Re-download the model from the Models page.",
                ) from cpu_exc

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
            **({"initial_prompt": self.initial_prompt} if self.initial_prompt else {}),
        )
        segments = [_to_segment(s) for s in raw]
        return TranscribeResult(segments=segments, language=None if lang == "auto" else lang)


def _to_segment(raw: Any) -> Segment:
    # pywhispercpp timestamps are centiseconds.
    return Segment(text=str(raw.text).strip(), t0_ms=int(raw.t0) * 10, t1_ms=int(raw.t1) * 10)
