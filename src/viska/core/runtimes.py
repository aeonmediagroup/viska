"""Pinned external runtimes that Viska downloads on demand (CrispASR for Cohere).

``data/runtimes.json`` lists exact archives (URL, sha256, size) per platform. A
runtime is described to the download manager as a synthetic catalog model with
``engine == "runtime"``; it never appears in :func:`load_catalog`. Archives are
extracted into ``<models dir>/runtimes/<pin id>/``.
"""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

from viska.core.models.catalog import (
    CatalogModel,
    ModelLicense,
    current_platform,
)
from viska.core.models.registry import RUNTIME_ENGINE, sidecar_path

log = logging.getLogger("viska.runtimes")

BUNDLED_RUNTIMES = Path(__file__).parent.parent / "data" / "runtimes.json"


@dataclass(frozen=True)
class RuntimePin:
    id: str
    runtime: str
    version: str
    platform: str
    requires: tuple[str, ...]
    url: str
    sha256: str
    size_bytes: int
    executable: str  # path of the binary inside the archive, "/" separated
    license: ModelLicense


def _parse_pin(raw: object) -> RuntimePin | None:
    if not isinstance(raw, dict):
        return None
    try:
        lic = raw["license"]
        requires = raw.get("requires", [])
        if not (isinstance(requires, list) and all(isinstance(r, str) for r in requires)):
            return None
        pin = RuntimePin(
            id=str(raw["id"]),
            runtime=str(raw["runtime"]),
            version=str(raw["version"]),
            platform=str(raw["platform"]),
            requires=tuple(requires),
            url=str(raw["url"]),
            sha256=str(raw["sha256"]),
            size_bytes=int(raw["size_bytes"]),
            executable=str(raw["executable"]),
            license=ModelLicense(id=str(lic["id"]), url=str(lic.get("url", ""))),
        )
    except (KeyError, TypeError, ValueError):
        return None
    if not pin.url.startswith("https://") or pin.size_bytes <= 0:
        return None
    return pin


def load_runtime_pins(path: Path | None = None) -> tuple[RuntimePin, ...]:
    try:
        raw = json.loads((path or BUNDLED_RUNTIMES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("runtime pins unreadable")
        return ()
    entries = raw.get("runtimes") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return ()
    pins = [_parse_pin(entry) for entry in entries]
    return tuple(pin for pin in pins if pin is not None)


def parse_cpu_flags(cpuinfo: str) -> frozenset[str]:
    """CPU feature flags from the text of ``/proc/cpuinfo`` (first ``flags`` line)."""
    for line in cpuinfo.splitlines():
        key, _, value = line.partition(":")
        if key.strip().lower() == "flags":
            return frozenset(value.split())
    return frozenset()


def cpu_flags() -> frozenset[str]:
    """Features that matter for runtime selection (``avx2``); empty when unknown."""
    try:
        if sys.platform.startswith("linux"):
            return parse_cpu_flags(Path("/proc/cpuinfo").read_text(encoding="utf-8"))
        if sys.platform == "win32":
            import ctypes

            present = ctypes.windll.kernel32.IsProcessorFeaturePresent(40)
            return frozenset({"avx2"}) if present else frozenset()
    except Exception:
        return frozenset()
    return frozenset()


def select_runtime(
    runtime: str, platform: str | None = None, flags: frozenset[str] | None = None
) -> RuntimePin | None:
    """First pin (in file order) for this platform whose requirements the CPU meets."""
    platform = current_platform() if platform is None else platform
    flags = cpu_flags() if flags is None else flags
    for pin in load_runtime_pins():
        if pin.runtime == runtime and pin.platform == platform and set(pin.requires) <= flags:
            return pin
    return None


def runtime_model(pin: RuntimePin) -> CatalogModel:
    """Synthetic catalog entry so the download manager can fetch a runtime archive."""
    return CatalogModel(
        id=pin.id,
        name=f"CrispASR {pin.version}",
        engine=RUNTIME_ENGINE,
        format="archive",
        languages=("multi",),
        tier="",
        recommended=False,
        url=pin.url,
        sha256=pin.sha256,
        size_bytes=pin.size_bytes,
        license=pin.license,
        unpack=True,
    )


def runtimes_dir(models_directory: Path) -> Path:
    return models_directory / "runtimes"


def runtime_install_dir(pin: RuntimePin, models_directory: Path) -> Path:
    return runtimes_dir(models_directory) / pin.id


def runtime_executable(pin: RuntimePin, models_directory: Path) -> Path:
    return runtime_install_dir(pin, models_directory) / pin.executable


def runtime_installed(pin: RuntimePin, models_directory: Path) -> bool:
    """The binary exists and the install sidecar (written after extraction) exists."""
    return (
        runtime_executable(pin, models_directory).is_file()
        and sidecar_path(runtime_model(pin), models_directory).is_file()
    )


def pin_by_id(pin_id: str) -> RuntimePin | None:
    return next((pin for pin in load_runtime_pins() if pin.id == pin_id), None)


def runtime_for_model(model: CatalogModel) -> RuntimePin | None:
    if model.runtime == "crispasr":
        return select_runtime(model.runtime)
    return None


def runtime_ready_for(model: CatalogModel, models_directory: Path) -> bool:
    """True when the model needs no runtime, or its pinned runtime is installed."""
    if model.runtime != "crispasr":
        return True
    pin = runtime_for_model(model)
    return pin is not None and runtime_installed(pin, models_directory)
