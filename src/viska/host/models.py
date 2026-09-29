"""Which Whisper model the host serves for a language (host mode, B2b).

``suggest_host_models`` ranks catalog candidates for the host's hardware and
prefers what is already installed, so a host that only has a smaller model
still works. Nothing here downloads anything: the first-run guide (B5) offers
the ideal model when it is not installed yet.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from viska.core.models.catalog import Catalog, CatalogModel

SUGGESTED_LANGUAGES = ("sv", "en")
CUDA_LARGE_VRAM_MB = 10_000  # nvidia-smi reports MiB; a "10 GB" card shows 10240+
APPLE_LARGE_RAM_GB = 16.0
WHISPER_ENGINES = ("fasterwhisper", "whispercpp")
_TIERS = ("tiny", "base", "small", "medium", "large")

# Ideal picks first; ties inside a tier fall back to language-specific models.
_PREFERRED: dict[str, dict[str, tuple[str, ...]]] = {
    "sv": {
        "fasterwhisper": ("kb-whisper-large-ct2", "kb-whisper-medium-ct2"),
        "whispercpp": ("kb-whisper-large-ggml-q5", "kb-whisper-medium-ggml-q5"),
    },
    "en": {
        "fasterwhisper": ("whisper-large-v3-turbo-ct2", "whisper-medium-en-ct2"),
        "whispercpp": ("whisper-large-v3-turbo-ggml-q5", "whisper-medium-ggml-q5"),
    },
}


@dataclass(frozen=True)
class HostGpuInfo:
    """What the host machine can run. ``kind``: cuda | metal | vulkan | cpu."""

    kind: str
    vram_mb: int | None = None  # NVIDIA total VRAM
    ram_gb: float | None = None  # unified memory on Apple Silicon
    name: str = ""  # marketing name of the device, for display only


@dataclass(frozen=True)
class HostModelSuggestion:
    language: str
    model_id: str  # the best *installed* candidate, else the ideal one
    installed: bool
    ideal_id: str  # what this hardware should ideally serve


def probe_host_gpu() -> HostGpuInfo:
    """Detect the accelerator (cached by core.gpu) plus VRAM/RAM figures."""
    from viska.core.gpu import detect_acceleration, probe_vram
    from viska.core.sysinfo import system_ram_gb

    status = detect_acceleration()
    if status.profile == "nvidia-cuda" and status.active:
        memory = probe_vram()
        return HostGpuInfo(
            "cuda", vram_mb=memory.total_mb if memory else None, name=status.device_name
        )
    if status.profile == "apple-metal" and status.active:
        return HostGpuInfo("metal", ram_gb=system_ram_gb(), name=status.device_name)
    if status.profile == "vulkan" and status.active:
        return HostGpuInfo("vulkan", name=status.device_name)
    return HostGpuInfo("cpu")


def _plan(gpu: HostGpuInfo) -> tuple[str, str]:
    """(engine, target tier) for the hardware."""
    if gpu.kind == "cuda":
        large = gpu.vram_mb is not None and gpu.vram_mb >= CUDA_LARGE_VRAM_MB
        return "fasterwhisper", "large" if large else "medium"
    if gpu.kind == "metal":
        big = gpu.ram_gb is not None and gpu.ram_gb >= APPLE_LARGE_RAM_GB
        return "whispercpp", "large" if big else "medium"
    if gpu.kind == "vulkan":
        return "whispercpp", "medium"
    return "whispercpp", "small"


def ranked_candidates(
    language: str, gpu: HostGpuInfo, catalog: Catalog
) -> list[CatalogModel]:
    """Catalog models for ``language``, best first for this host."""
    engine, target = _plan(gpu)
    limit = _TIERS.index(target)
    preferred = _PREFERRED.get(language, {})

    def key(model: CatalogModel) -> tuple[int, int, int, int]:
        order = preferred.get(model.engine, ())
        return (
            0 if model.engine == engine else 1,  # the hardware's own engine first
            -_TIERS.index(model.tier),  # then as close to the target tier as allowed
            order.index(model.id) if model.id in order else len(order),
            0 if "multi" not in model.languages else 1,  # language specialists first
        )

    candidates = [
        m
        for m in catalog.models
        if m.engine in WHISPER_ENGINES
        and m.tier in _TIERS
        and _TIERS.index(m.tier) <= limit
        and m.supports_language(language)
    ]
    return sorted(candidates, key=key)


def picker_candidates(
    language: str, gpu: HostGpuInfo, catalog: Catalog
) -> list[CatalogModel]:
    """The models offered in the host's model picker: medium and large Whisper
    models (CT2 and ggml) for ``language``, the hardware's best fit first."""
    ranked = ranked_candidates(language, gpu, catalog)
    offered = [m for m in ranked if m.tier in ("medium", "large")]
    for model in catalog.models:  # larger than this hardware's target: still selectable
        if (
            model not in ranked
            and model.engine in WHISPER_ENGINES
            and model.tier in ("medium", "large")
            and model.supports_language(language)
        ):
            offered.append(model)
    return offered or ranked


def suggest_host_models(
    gpu_info: HostGpuInfo, installed: Collection[str], catalog: Catalog
) -> dict[str, HostModelSuggestion]:
    """Suggestions for sv and en. Prefers installed models, keeps the ideal id."""
    result: dict[str, HostModelSuggestion] = {}
    for language in SUGGESTED_LANGUAGES:
        ranked = ranked_candidates(language, gpu_info, catalog)
        if not ranked:
            continue
        chosen = next((m for m in ranked if m.id in installed), ranked[0])
        result[language] = HostModelSuggestion(
            language=language,
            model_id=chosen.id,
            installed=chosen.id in installed,
            ideal_id=ranked[0].id,
        )
    return result
