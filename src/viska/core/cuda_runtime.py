"""Read-only CUDA runtime checks used by Viska's optional NVIDIA setup.

The module deliberately has no Qt dependencies so that the Debian helper and
the application can use the same diagnostics.  A probe must never raise: CUDA
is optional and a CPU-only Viska installation is always supported.
"""

from __future__ import annotations

import importlib.util
import json
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from typing import Any

from viska.core.startup import no_console_subprocess_kwargs

_NVIDIA_SMI_TIMEOUT_S = 5


@dataclass(frozen=True)
class CudaRuntimeStatus:
    """A serializable snapshot of the optional NVIDIA runtime."""

    system: str
    architecture: str
    nvidia_smi_found: bool
    gpu_names: tuple[str, ...]
    driver_version: str | None
    faster_whisper_installed: bool
    ctranslate2_installed: bool
    cuda_device_count: int | None
    supported_compute_types: tuple[str, ...]
    state: str
    action: str
    detail: str = ""

    @property
    def cuda_ready(self) -> bool:
        return self.state == "ready"

    def as_dict(self) -> dict[str, Any]:
        """Return JSON-friendly values while retaining stable public names."""
        return asdict(self)


def _nvidia_smi() -> tuple[bool, tuple[str, ...], str | None, str]:
    """Return GPU names and driver versions without treating failures as fatal."""
    if shutil.which("nvidia-smi") is None:
        return False, (), None, "nvidia-smi is not installed or not on PATH"
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version",
                "--format=csv,noheader",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=_NVIDIA_SMI_TIMEOUT_S,
            **no_console_subprocess_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return True, (), None, f"nvidia-smi could not run: {exc}"
    if result.returncode != 0:
        error = (result.stderr or result.stdout or "nvidia-smi failed").strip()
        return True, (), None, error

    names: list[str] = []
    versions: list[str] = []
    for line in result.stdout.splitlines():
        name, separator, version = line.partition(",")
        if name.strip():
            names.append(name.strip())
        if separator and version.strip():
            versions.append(version.strip())
    driver = versions[0] if versions else None
    return True, tuple(names), driver, ""


def _module_installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _ctranslate2_capabilities() -> tuple[int | None, tuple[str, ...], str]:
    """Query CTranslate2 itself rather than infer CUDA availability from a driver."""
    try:
        import ctranslate2  # type: ignore[import-not-found]
    except Exception as exc:  # Import errors can include missing shared libraries.
        return None, (), f"CTranslate2 import failed: {exc}"
    try:
        count = int(ctranslate2.get_cuda_device_count())
        compute_types = tuple(sorted(ctranslate2.get_supported_compute_types("cuda")))
        return count, compute_types, ""
    except Exception as exc:
        return None, (), f"CTranslate2 CUDA probe failed: {exc}"


def probe_cuda_runtime() -> CudaRuntimeStatus:
    """Inspect the current runtime without installing or changing anything."""
    system = platform.system()
    architecture = platform.machine()
    smi_found, gpu_names, driver_version, smi_detail = _nvidia_smi()
    faster_whisper_installed = _module_installed("faster_whisper")
    ctranslate2_installed = _module_installed("ctranslate2")
    device_count: int | None = None
    compute_types: tuple[str, ...] = ()
    ct2_detail = ""
    if ctranslate2_installed:
        device_count, compute_types, ct2_detail = _ctranslate2_capabilities()

    if system != "Linux":
        state = "unsupported-platform"
        action = (
            "NVIDIA CUDA acceleration is currently available through Viska's Linux package only."
        )
    elif not smi_found or not gpu_names:
        state = "driver-unavailable"
        action = (
            "Install and configure a supported NVIDIA driver, then run "
            "'viska-gpu-setup install'. This helper never installs GPU drivers."
        )
    elif not faster_whisper_installed or not ctranslate2_installed:
        state = "cuda-extra-missing"
        action = "Run 'viska-gpu-setup install' to install Viska's optional CUDA runtime."
    elif device_count is None or device_count < 1 or not compute_types:
        state = "cuda-unavailable"
        action = (
            "CTranslate2 cannot use CUDA. Check the NVIDIA driver and CUDA library paths, "
            "then run 'viska-gpu-setup status'."
        )
    else:
        state = "ready"
        action = "CUDA acceleration is ready for faster-whisper."

    detail = "; ".join(item for item in (smi_detail, ct2_detail) if item)
    return CudaRuntimeStatus(
        system=system,
        architecture=architecture,
        nvidia_smi_found=smi_found,
        gpu_names=gpu_names,
        driver_version=driver_version,
        faster_whisper_installed=faster_whisper_installed,
        ctranslate2_installed=ctranslate2_installed,
        cuda_device_count=device_count,
        supported_compute_types=compute_types,
        state=state,
        action=action,
        detail=detail,
    )


def main(argv: list[str] | None = None) -> int:
    """Print a machine-readable status for ``viska-gpu-setup`` and support tools."""
    args = sys.argv[1:] if argv is None else argv
    if any(arg not in ("--json", "--require-cuda") for arg in args):
        print("usage: python -m viska.core.cuda_runtime [--json] [--require-cuda]", file=sys.stderr)
        return 2
    status = probe_cuda_runtime()
    print(json.dumps(status.as_dict(), sort_keys=True))
    return 0 if "--require-cuda" not in args or status.cuda_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
