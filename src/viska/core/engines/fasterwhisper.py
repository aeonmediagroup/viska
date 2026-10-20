"""faster-whisper (CTranslate2) engine — the optional [ct2] extra (S5-1).

Loads a CT2 model directory (multi-file catalog entries). Streams real
per-segment partials since CT2 decoding yields segments lazily.
"""

from __future__ import annotations

import importlib.util
import os
import sys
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

_av_dll_directory: object | None = None


def prepare_windows_av_dlls() -> None:
    """Keep PyAV's bundled FFmpeg directory in the Windows DLL search path."""
    global _av_dll_directory
    if sys.platform != "win32" or _av_dll_directory is not None:
        return
    spec = importlib.util.find_spec("av")
    if spec is None or spec.origin is None:
        return
    libraries = Path(spec.origin).resolve().parent.parent / "av.libs"
    add_directory = getattr(os, "add_dll_directory", None)
    if libraries.is_dir() and add_directory is not None:
        _av_dll_directory = add_directory(str(libraries))


class FasterWhisperEngine(STTEngine):
    id = "fasterwhisper"
    name = "faster-whisper"

    def __init__(self, model_dir: Path, threads: int = 0, device: str = "auto") -> None:
        self._model_dir = model_dir
        self._threads = threads
        self._device = device
        self._model: Any = None
        self.requested_accelerator = device
        self.active_accelerator = "cpu"
        self.accelerator_device = ""
        self.accelerator_driver = ""
        self.accelerator_fallback = ""

    def _resolve_device(self) -> tuple[str, str]:
        """Return a CUDA device only after CTranslate2 confirms it is usable."""
        device = self._device
        runtime = None
        if device == "auto":
            from viska.core.cuda_runtime import probe_cuda_runtime

            runtime = probe_cuda_runtime()
            device = "cuda" if runtime.cuda_ready else "cpu"
        # CTranslate2's packaged GPU path is CUDA-only. Metal and Vulkan are
        # GGML/whisper.cpp profiles, never pretend they apply to CT2.
        if device != "cuda":
            if device not in ("auto", "cpu"):
                self.accelerator_fallback = "CT2 models require NVIDIA CUDA; using CPU"
            return "cpu", "auto"

        if runtime is None:
            from viska.core.cuda_runtime import probe_cuda_runtime

            runtime = probe_cuda_runtime()
        if "int8_float16" in runtime.supported_compute_types:
            return device, "int8_float16"
        if "float16" in runtime.supported_compute_types:
            return device, "float16"
        return device, "auto"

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
            prepare_windows_av_dlls()
            from faster_whisper import WhisperModel
        except ImportError as exc:
            packaged_windows = sys.platform == "win32" and getattr(sys, "frozen", False)
            hint = (
                "The Viska installation is incomplete. Reinstall the current Windows package "
                "and use Help → Copy diagnostics if the error remains."
                if packaged_windows
                else 'Install the CT2 extra: pip install "viska[ct2]"'
            )
            raise EngineUnavailable(f"faster-whisper is not installed: {exc}", hint=hint) from exc
        device, compute = self._resolve_device()
        kwargs: dict[str, Any] = {"device": device, "compute_type": compute}
        if self._threads > 0 and device == "cpu":
            kwargs["cpu_threads"] = self._threads
        try:
            self._model = WhisperModel(str(self._model_dir), **kwargs)
            self.active_accelerator = "nvidia-cuda" if device == "cuda" else "cpu"
        except Exception as exc:
            if device != "cpu":
                # Missing CUDA libs/driver trouble must never block dictation.
                self._model = WhisperModel(str(self._model_dir), device="cpu", compute_type="auto")
                self.active_accelerator = "cpu"
                self.accelerator_fallback = str(exc)
            else:
                raise EngineUnavailable(
                    f"faster-whisper failed to load: {exc}",
                    hint="Re-download the model from the Models page.",
                ) from exc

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
        prompt = getattr(self, "initial_prompt", "")
        raw_segments, info = self._model.transcribe(
            audio.astype(np.float32, copy=False),
            language=lang,
            beam_size=5,
            # Conditioning on earlier text lets one misheard phrase repeat or
            # spill into silence; each dictation should stand on its own.
            condition_on_previous_text=False,
            **({"initial_prompt": prompt}
               if prompt else {}),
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
