"""Regression coverage for the read-only optional CUDA runtime probe."""

from __future__ import annotations

import json

import viska.core.cuda_runtime as runtime


def test_ready_probe_reports_driver_packages_and_ct2_capabilities(monkeypatch) -> None:
    monkeypatch.setattr(runtime.platform, "system", lambda: "Linux")
    monkeypatch.setattr(runtime.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(runtime, "_nvidia_smi", lambda: (True, ("RTX 4070",), "555.42", ""))
    monkeypatch.setattr(
        runtime, "_module_installed", lambda name: name in {"faster_whisper", "ctranslate2"}
    )
    monkeypatch.setattr(
        runtime, "_ctranslate2_capabilities", lambda: (1, ("float16", "int8_float16"), "")
    )

    status = runtime.probe_cuda_runtime()

    assert status.cuda_ready
    assert status.gpu_names == ("RTX 4070",)
    assert status.driver_version == "555.42"
    assert status.cuda_device_count == 1
    assert status.supported_compute_types == ("float16", "int8_float16")


def test_missing_driver_is_actionable_without_importing_cuda(monkeypatch) -> None:
    monkeypatch.setattr(runtime.platform, "system", lambda: "Linux")
    monkeypatch.setattr(runtime.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(
        runtime, "_nvidia_smi", lambda: (False, (), None, "nvidia-smi is not installed")
    )
    monkeypatch.setattr(runtime, "_module_installed", lambda _: False)

    status = runtime.probe_cuda_runtime()

    assert status.state == "driver-unavailable"
    assert status.architecture == "aarch64"
    assert "never installs GPU drivers" in status.action


def test_ct2_failure_never_raises_and_requires_cuda(monkeypatch, capsys) -> None:
    monkeypatch.setattr(runtime.platform, "system", lambda: "Linux")
    monkeypatch.setattr(runtime.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(runtime, "_nvidia_smi", lambda: (True, ("RTX",), "550.1", ""))
    monkeypatch.setattr(runtime, "_module_installed", lambda _: True)
    monkeypatch.setattr(
        runtime, "_ctranslate2_capabilities", lambda: (None, (), "missing libcudnn")
    )

    assert runtime.main(["--json", "--require-cuda"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "cuda-unavailable"
    assert payload["detail"] == "missing libcudnn"


def test_non_linux_is_reported_as_unsupported(monkeypatch) -> None:
    monkeypatch.setattr(runtime.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(runtime.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(runtime, "_nvidia_smi", lambda: (False, (), None, ""))
    monkeypatch.setattr(runtime, "_module_installed", lambda _: False)

    status = runtime.probe_cuda_runtime()

    assert status.state == "unsupported-platform"
    assert "Linux package only" in status.action
