"""Cross-platform local-STT accelerator detection.

Detection is deliberately conservative: a driver being visible is *detected*,
but acceleration becomes *active* only when the matching Viska native backend
is present. This prevents a green GPU label from promising a CPU fallback.
"""

from __future__ import annotations

import functools
import importlib.util
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from viska.core.startup import no_console_subprocess_kwargs

_PROBE_TIMEOUT_S = 5


@dataclass(frozen=True)
class GpuStatus:
    """Compatibility summary used by onboarding and older QML bindings."""

    kind: str  # "cuda" | "vulkan" | "none"
    detail: str = ""
    fix_hint: str = ""


@dataclass(frozen=True)
class AcceleratorStatus:
    """The requested-backend-safe accelerator state for local models."""

    profile: str  # cpu | apple-metal | vulkan | nvidia-cuda
    state: str  # active | detected | unavailable
    device_name: str = ""
    driver: str = ""
    backend_available: bool = False
    integrated: bool = False
    detail: str = ""

    @property
    def active(self) -> bool:
        return self.state == "active" and self.backend_available


def _run_ok(cmd: list[str]) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=_PROBE_TIMEOUT_S,
            check=False,
            text=True,
            **no_console_subprocess_kwargs(),
        )
        return result.returncode == 0, (result.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


@dataclass(frozen=True)
class GpuMemory:
    """NVIDIA VRAM in MiB, as reported by nvidia-smi."""

    total_mb: int
    free_mb: int


def probe_vram() -> GpuMemory | None:
    """Total/free VRAM of the largest NVIDIA GPU, or None when nvidia-smi is unusable."""
    if shutil.which("nvidia-smi") is None:
        return None
    ok, out = _run_ok(
        [
            "nvidia-smi",
            "--query-gpu=memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ]
    )
    if not ok:
        return None
    best: GpuMemory | None = None
    for line in out.splitlines():
        parts = [part.strip() for part in line.split(",")]
        try:
            candidate = GpuMemory(total_mb=int(parts[0]), free_mb=int(parts[1]))
        except (IndexError, ValueError):
            continue
        if best is None or candidate.total_mb > best.total_mb:
            best = candidate
    return best


def _runtime_library_roots() -> tuple[Path, ...]:
    """Return package and frozen-app roots that may hold ggml backends."""
    roots: list[Path] = []
    for module_name in ("pywhispercpp", "_pywhispercpp"):
        try:
            spec = importlib.util.find_spec(module_name)
        except (ImportError, ValueError, AttributeError):
            spec = None
        if spec is not None and spec.submodule_search_locations:
            roots.extend(Path(root) for root in spec.submodule_search_locations)
        if spec is not None and spec.origin and spec.origin not in ("built-in", "frozen"):
            roots.append(Path(spec.origin).parent)
    frozen_root = getattr(sys, "_MEIPASS", None)
    if isinstance(frozen_root, str) and frozen_root:
        roots.append(Path(frozen_root))
    executable = Path(sys.executable)
    roots.extend((executable.parent / "Frameworks", executable.parent.parent / "Frameworks"))
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return tuple(unique)


def _package_has_library(fragment: str) -> bool:
    """Look for a packaged whisper.cpp backend without importing native code."""
    for root in _runtime_library_roots():
        try:
            if any(fragment in item.name.lower() for item in root.glob("*")):
                return True
            # `_pywhispercpp` lives in the site-packages root. Do not recurse
            # through every installed dependency at app launch; package and
            # frozen Framework roots are small and may legitimately nest libs.
            if root.name != "site-packages" and any(
                fragment in item.name.lower() for item in root.rglob("*")
            ):
                return True
        except OSError:
            continue
    return False


def whispercpp_metal_backend_available() -> bool:
    """Whether the installed pywhispercpp bundle contains the Metal backend."""
    return _package_has_library("ggml-metal")


def whispercpp_vulkan_backend_available() -> bool:
    """Whether the installed Linux pywhispercpp wheel contains Vulkan support."""
    if _package_has_library("ggml-vulkan"):
        return True
    # Some pywhispercpp builds link the backend directly into their extension
    # instead of shipping a separate libggml-vulkan shared object.
    try:
        for root in _runtime_library_roots():
            extensions = list(root.glob("*.so"))
            if root.name != "site-packages":
                extensions.extend(root.rglob("*.so"))
            for extension in extensions:
                ok, output = _run_ok(["ldd", str(extension)])
                if ok and "libvulkan" in output.lower():
                    return True
    except OSError:
        pass
    return False


def _vulkan_device() -> tuple[bool, str, str, bool]:
    """Return the first physical integrated or discrete Vulkan device."""
    if shutil.which("vulkaninfo") is None:
        return False, "", "", False
    ok, output = _run_ok(["vulkaninfo", "--summary"])
    if not ok:
        return False, "", "", False
    blocks = re.split(r"(?m)^\s*GPU\d+\s*:\s*$", output)
    for block in blocks[1:]:
        fields = {
            match.group(1): match.group(2).strip()
            for match in re.finditer(
                r"(?m)^\s*(deviceName|deviceType|driverVersion|driverInfo)\s*=\s*(.*?)\s*$",
                block,
            )
        }
        device_type = fields.get("deviceType", "")
        if device_type not in (
            "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU",
            "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU",
        ):
            continue
        name = fields.get("deviceName", "")
        if not name:
            continue
        driver_info = fields.get("driverInfo", "")
        driver_version = fields.get("driverVersion", "")
        driver = (
            f"{driver_info} ({driver_version})"
            if driver_info and driver_version
            else driver_info or driver_version
        )
        return (
            True,
            name,
            driver,
            device_type == "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU",
        )
    return False, "", "", False


def _nvidia_status() -> AcceleratorStatus | None:
    try:
        from viska.core.cuda_runtime import probe_cuda_runtime

        runtime = probe_cuda_runtime()
    except Exception:
        return None
    if runtime.cuda_ready:
        return AcceleratorStatus(
            "nvidia-cuda",
            "active",
            runtime.gpu_names[0] if runtime.gpu_names else "NVIDIA GPU",
            runtime.driver_version or "",
            True,
            False,
            "CTranslate2 CUDA runtime verified",
        )
    if runtime.gpu_names:
        return AcceleratorStatus(
            "nvidia-cuda",
            "detected",
            runtime.gpu_names[0],
            runtime.driver_version or "",
            False,
            False,
            runtime.action,
        )
    return None


def _detect_acceleration() -> AcceleratorStatus:
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Darwin" and machine in ("arm64", "aarch64"):
        backend = whispercpp_metal_backend_available()
        return AcceleratorStatus(
            "apple-metal",
            "active" if backend else "detected",
            "Apple Silicon",
            "",
            backend,
            True,
            "whisper.cpp Metal backend " + ("verified" if backend else "not packaged"),
        )
    if system == "Linux":
        nvidia = _nvidia_status()
        if nvidia is not None:
            return nvidia
        found, name, driver, integrated = _vulkan_device()
        if found:
            backend = whispercpp_vulkan_backend_available()
            return AcceleratorStatus(
                "vulkan",
                "active" if backend else "detected",
                name,
                driver,
                backend,
                integrated,
                "Viska Vulkan whisper.cpp backend "
                + ("verified" if backend else "is not installed"),
            )
    return AcceleratorStatus("cpu", "unavailable", detail="No verified local GPU accelerator")


@functools.lru_cache(maxsize=1)
def detect_acceleration() -> AcceleratorStatus:
    return _detect_acceleration()


def resolve_ggml_accelerator(requested: str) -> tuple[str, AcceleratorStatus]:
    """Resolve a GGML model request to CPU, Metal or Vulkan without guessing."""
    status = detect_acceleration()
    if requested == "cpu":
        return "cpu", status
    expected = {"metal": "apple-metal", "vulkan": "vulkan"}.get(requested)
    if requested == "auto":
        expected = status.profile
    if expected in ("apple-metal", "vulkan") and status.profile == expected and status.active:
        return expected, status
    return "cpu", status


def _detect() -> GpuStatus:
    """Legacy portable GPU summary. New code should use detect_acceleration."""
    # Preserve onboarding's historical driver hint. The models controller uses
    # detect_acceleration/CTranslate2 for the stricter active state.
    if shutil.which("nvidia-smi") is not None:
        ok, out = _run_ok(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
        if ok and out:
            return GpuStatus("cuda", out.splitlines()[0].strip(), "CUDA runtime not verified")
    status = detect_acceleration()
    if status.profile == "nvidia-cuda":
        return GpuStatus("cuda", status.device_name, status.detail)
    if status.profile == "vulkan":
        return GpuStatus("vulkan", status.device_name, status.detail)
    return GpuStatus(
        "none",
        "no GPU acceleration detected — using CPU",
        "NVIDIA requires the optional CUDA runtime; AMD uses the bundled Vulkan runtime. "
        + status.detail,
    )


@functools.lru_cache(maxsize=1)
def detect_gpu() -> GpuStatus:
    return _detect()
