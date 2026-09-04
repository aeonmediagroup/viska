"""Static regression coverage for release packaging CI."""

from pathlib import Path


def test_linux_release_ci_uses_portable_wheels_and_a_clean_ubuntu_smoke_test() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    release_tag_rule = "if: '$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+(-build\\.[0-9]+)?$/'"

    vulkan_job = ci.split("vulkan-wheel:", 1)[1].split("deb-package:", 1)[0]
    assert '"python:3.11-bookworm", "python:3.12-bookworm", "python:3.13-bookworm"' in vulkan_job
    assert "-DGGML_NATIVE=OFF" in vulkan_job
    assert "Vulkan-Headers/tar.gz/v1.3.280" in vulkan_job
    assert "717b49c52dbd37c78cf2f7f0fc715292c42e74841219e6cca918cd293ad5dce4" in vulkan_job
    assert "-DCMAKE_INSTALL_PREFIX=/usr/local" in vulkan_job
    assert "cmake --install /tmp/vulkan-headers-build" in vulkan_job
    assert "-DVulkan_INCLUDE_DIR=/usr/local/include" in vulkan_job
    assert release_tag_rule in vulkan_job

    deb_job = ci.split("deb-package:", 1)[1].split("ubuntu-package-smoke:", 1)[0]
    assert "image: python:3.13-bookworm" in deb_job
    assert release_tag_rule in deb_job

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
    assert release_tag_rule in smoke_job

    debian_smoke_job = ci.split("debian-package-smoke:", 1)[1].split("arch-package:", 1)[0]
    assert "image: debian:12" in debian_smoke_job
    assert "job: deb-package" in debian_smoke_job
    assert "/usr/bin/viska --version" in debian_smoke_job
    assert "ggml-tiny-q5_1.bin" in debian_smoke_job
    assert "'use_gpu': False" in debian_smoke_job
    assert release_tag_rule in debian_smoke_job


def test_arch_release_ci_builds_and_smoke_tests_the_binary_package() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    release_tag_rule = "if: '$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+(-build\\.[0-9]+)?$/'"

    package_job = ci.split("arch-package:", 1)[1].split("arch-package-smoke:", 1)[0]
    assert "image: archlinux:base-devel" in package_job
    assert "python -m build --wheel --no-isolation" in package_job
    assert "makepkg --nodeps --noconfirm" in package_job
    assert "dist/arch/viska-*-x86_64.pkg.tar.zst" in package_job
    assert release_tag_rule in package_job

    smoke_job = ci.split("arch-package-smoke:", 1)[1].split("windows-preview:", 1)[0]
    assert "image: archlinux:base-devel" in smoke_job
    assert "pacman -U --noconfirm --needed dist/arch/viska-*-x86_64.pkg.tar.zst" in smoke_job
    assert "/usr/bin/viska --version" in smoke_job
    assert "QT_QPA_PLATFORM=offscreen" in smoke_job
    assert "ggml-tiny-q5_1.bin" in smoke_job
    assert "'use_gpu': False" in smoke_job
    assert release_tag_rule in smoke_job


def test_windows_preview_stays_manual() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    windows_job = ci.split("windows-preview:", 1)[1]

    assert "- when: manual" in windows_job
    assert "CI_COMMIT_TAG" not in windows_job


def test_windows_shell_preflight_precedes_expensive_build_dependencies() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    windows_job = ci.split("windows-preview:", 1)[1]
    assert windows_job.index("choco install python311") < windows_job.index(
        "packaging/windows/test_process_helpers.ps1"
    ) < windows_job.index("-m pip install")
    artifacts = windows_job.split("  artifacts:", 1)[1]
    assert "dist/windows/Viska-windows-x64.zip" in artifacts
    assert "- dist/windows/Viska/\n" not in artifacts
