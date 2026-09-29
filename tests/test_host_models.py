"""Host model suggestions (B2b) against the bundled catalog."""

from __future__ import annotations

import subprocess

import pytest

from viska.core import gpu
from viska.core.models.catalog import load_catalog
from viska.host.models import HostGpuInfo, ranked_candidates, suggest_host_models


@pytest.fixture(scope="module")
def catalog():
    return load_catalog()


def ids(suggestions):
    return {lang: s.model_id for lang, s in suggestions.items()}


def test_cuda_with_10gb_gets_large_ct2(catalog):
    s = suggest_host_models(HostGpuInfo("cuda", vram_mb=10240), set(), catalog)
    assert ids(s) == {"sv": "kb-whisper-large-ct2", "en": "whisper-large-v3-turbo-ct2"}
    assert not s["sv"].installed and not s["en"].installed


def test_cuda_below_10gb_gets_medium(catalog):
    s = suggest_host_models(HostGpuInfo("cuda", vram_mb=8192), set(), catalog)
    assert ids(s) == {"sv": "kb-whisper-medium-ct2", "en": "whisper-medium-en-ct2"}


def test_cuda_unknown_vram_is_conservative(catalog):
    s = suggest_host_models(HostGpuInfo("cuda", vram_mb=None), set(), catalog)
    assert s["sv"].model_id == "kb-whisper-medium-ct2"


def test_apple_silicon_uses_ggml_metal_models(catalog):
    s = suggest_host_models(HostGpuInfo("metal", ram_gb=32), set(), catalog)
    assert ids(s) == {"sv": "kb-whisper-large-ggml-q5", "en": "whisper-large-v3-turbo-ggml-q5"}
    small = suggest_host_models(HostGpuInfo("metal", ram_gb=8), set(), catalog)
    assert small["sv"].model_id == "kb-whisper-medium-ggml-q5"


def test_cpu_only_host_gets_small_ggml(catalog):
    s = suggest_host_models(HostGpuInfo("cpu"), set(), catalog)
    assert s["sv"].model_id == "kb-whisper-small-ggml-q5"
    assert catalog.by_id(s["en"].model_id).engine == "whispercpp"


def test_installed_model_is_preferred_and_ideal_is_kept(catalog):
    s = suggest_host_models(
        HostGpuInfo("cuda", vram_mb=24000), {"kb-whisper-small-ct2"}, catalog
    )
    assert s["sv"].model_id == "kb-whisper-small-ct2" and s["sv"].installed
    assert s["sv"].ideal_id == "kb-whisper-large-ct2"
    assert not s["en"].installed  # nothing installed for English


def test_falls_back_to_other_whisper_engine_when_only_that_is_installed(catalog):
    s = suggest_host_models(
        HostGpuInfo("cuda", vram_mb=24000), {"kb-whisper-small-ggml-q5"}, catalog
    )
    assert s["sv"].model_id == "kb-whisper-small-ggml-q5" and s["sv"].installed


def test_installed_ideal_wins_over_smaller(catalog):
    s = suggest_host_models(
        HostGpuInfo("cuda", vram_mb=24000),
        {"kb-whisper-large-ct2", "kb-whisper-small-ct2"},
        catalog,
    )
    assert s["sv"].model_id == "kb-whisper-large-ct2"


def test_candidates_respect_language_engine_and_tier(catalog):
    ranked = ranked_candidates("en", HostGpuInfo("cuda", vram_mb=12000), catalog)
    assert ranked and all(m.supports_language("en") for m in ranked)
    assert ranked[0].id == "whisper-large-v3-turbo-ct2"
    assert all(m.engine in ("fasterwhisper", "whispercpp") for m in ranked)
    medium = ranked_candidates("sv", HostGpuInfo("cuda", vram_mb=6000), catalog)
    assert all(m.tier != "large" for m in medium)


# -- VRAM probe ---------------------------------------------------------------
def _fake_run(stdout: str, returncode: int = 0):
    def run(cmd, **kwargs):
        assert cmd == [
            "nvidia-smi",
            "--query-gpu=memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ]
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    return run


def test_probe_vram_parses_largest_gpu(monkeypatch):
    monkeypatch.setattr(gpu.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(gpu.subprocess, "run", _fake_run("8192, 7000\n24576, 20000\n"))
    assert gpu.probe_vram() == gpu.GpuMemory(total_mb=24576, free_mb=20000)


def test_probe_vram_none_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(gpu.shutil, "which", lambda name: None)
    assert gpu.probe_vram() is None


def test_probe_vram_none_on_failure_or_garbage(monkeypatch):
    monkeypatch.setattr(gpu.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(gpu.subprocess, "run", _fake_run("", returncode=9))
    assert gpu.probe_vram() is None
    monkeypatch.setattr(gpu.subprocess, "run", _fake_run("N/A, N/A\n"))
    assert gpu.probe_vram() is None


def test_picker_offers_medium_and_large_of_both_engines(catalog):
    from viska.host.models import picker_candidates

    gpu_info = HostGpuInfo("cuda", vram_mb=32607)
    sv = picker_candidates("sv", gpu_info, catalog)
    assert sv[0].id == "kb-whisper-large-ct2"  # the hardware's best fit first
    assert {m.engine for m in sv} == {"fasterwhisper", "whispercpp"}
    assert {m.tier for m in sv} <= {"medium", "large"}
    assert all(m.supports_language("sv") for m in sv)
    assert len({m.id for m in sv}) == len(sv)


def test_picker_still_offers_larger_models_than_the_hardware_target(catalog):
    from viska.host.models import picker_candidates

    small_gpu = HostGpuInfo("cuda", vram_mb=6000)  # target tier: medium
    ids_ = [m.id for m in picker_candidates("sv", small_gpu, catalog)]
    assert ids_[0] == "kb-whisper-medium-ct2"
    assert "kb-whisper-large-ct2" in ids_


def test_probe_reports_the_device_name(monkeypatch):
    from viska.core.gpu import AcceleratorStatus, GpuMemory
    from viska.host import models as host_models

    monkeypatch.setattr(
        gpu, "detect_acceleration",
        lambda: AcceleratorStatus("nvidia-cuda", "active", "NVIDIA GeForce RTX 5090", "", True),
    )
    monkeypatch.setattr(gpu, "probe_vram", lambda: GpuMemory(32607, 30000))
    info = host_models.probe_host_gpu()
    assert (info.kind, info.vram_mb, info.name) == ("cuda", 32607, "NVIDIA GeForce RTX 5090")
