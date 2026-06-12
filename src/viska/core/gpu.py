"""GPU detection for local STT acceleration (S5-7).

NVIDIA (CUDA) is the first-class path: faster-whisper + the pip-installed
CUDA libraries from the [cuda] extra. Vulkan-capable systems (AMD/Intel/
NVIDIA) can run whisper.cpp with GPU offload, but that requires a source
build of pywhispercpp — detection surfaces the instructions instead of
pretending. Detection must never raise; results are cached per process.
"""

from __future__ import annotations

import functools
import shutil
import subprocess
from dataclasses import dataclass

_PROBE_TIMEOUT_S = 5

VULKAN_BUILD_HINT = (
    "whisper.cpp can use Vulkan after a source build: "
    'GGML_VULKAN=1 pip install --force-reinstall --no-binary :all: pywhispercpp'
)


@dataclass(frozen=True)
class GpuStatus:
    kind: str  # "cuda" | "vulkan" | "none"
    detail: str = ""
    fix_hint: str = ""


def _run_ok(cmd: list[str]) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            cmd, capture_output=True, timeout=_PROBE_TIMEOUT_S, check=False, text=True
        )
        return result.returncode == 0, (result.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


def _detect() -> GpuStatus:
    if shutil.which("nvidia-smi") is not None:
        ok, out = _run_ok(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]
        )
        if ok and out:
            return GpuStatus("cuda", out.splitlines()[0].strip())
    if shutil.which("vulkaninfo") is not None:
        ok, _ = _run_ok(["vulkaninfo", "--summary"])
        if ok:
            return GpuStatus(
                "vulkan",
                "Vulkan-capable GPU detected",
                VULKAN_BUILD_HINT,
            )
    return GpuStatus(
        "none",
        "no GPU acceleration detected — using CPU",
        "NVIDIA: install drivers + the [cuda] extra. AMD/Intel: " + VULKAN_BUILD_HINT,
    )


@functools.lru_cache(maxsize=1)
def detect_gpu() -> GpuStatus:
    return _detect()
