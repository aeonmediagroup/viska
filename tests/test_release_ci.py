"""Static regression coverage for release-only Linux packaging CI."""

from pathlib import Path


def test_linux_release_ci_uses_portable_wheels_and_a_clean_ubuntu_smoke_test() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")

    vulkan_job = ci.split("vulkan-wheel:", 1)[1].split("deb-package:", 1)[0]
    assert '"python:3.11-bookworm", "python:3.12-bookworm", "python:3.13-bookworm"' in vulkan_job
    assert "-DGGML_NATIVE=OFF" in vulkan_job
    assert 'if: \'$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+$/\'' in vulkan_job

    deb_job = ci.split("deb-package:", 1)[1].split("ubuntu-package-smoke:", 1)[0]
    assert "image: python:3.13-bookworm" in deb_job
    assert 'if: \'$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+$/\'' in deb_job

    smoke_job = ci.split("ubuntu-package-smoke:", 1)[1].split("windows-preview:", 1)[0]
    assert "image: ubuntu:24.04" in smoke_job
    assert "job: deb-package" in smoke_job
    assert "--no-install-recommends" in smoke_job
    assert "ca-certificates curl" in smoke_job
    assert "/usr/bin/viska --version" in smoke_job
    assert "ggml-tiny-q5_1.bin" in smoke_job
    assert "'use_gpu': False" in smoke_job
    assert "mesa-vulkan-drivers" not in smoke_job
    assert "vulkan-tools" not in smoke_job


def test_windows_preview_stays_manual() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    windows_job = ci.split("windows-preview:", 1)[1]

    assert "- when: manual" in windows_job
    assert "CI_COMMIT_TAG" not in windows_job
