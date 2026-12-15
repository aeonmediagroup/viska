"""Static regression coverage for release packaging CI (GitHub Actions)."""

from pathlib import Path

WORKFLOW = Path(".github/workflows/packages.yml")
JOBS = (
    "vulkan-wheel",
    "deb-package",
    "ubuntu-package-smoke",
    "debian-package-smoke",
    "arch-package",
    "arch-package-smoke",
    "windows-preview",
)


def _jobs() -> dict[str, str]:
    """Split the workflow text into one block per top-level job."""
    text = WORKFLOW.read_text(encoding="utf-8")
    body = text.split("\njobs:\n", 1)[1]
    blocks: dict[str, str] = {}
    for index, name in enumerate(JOBS):
        start = body.index(f"\n  {name}:\n")
        following = [body.find(f"\n  {other}:\n") for other in JOBS[index + 1 :]]
        end = min((pos for pos in following if pos > start), default=len(body))
        blocks[name] = body[start:end]
    return blocks


def test_packages_workflow_runs_on_release_tags_and_by_hand() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    triggers = text.split("\njobs:\n", 1)[0]
    assert 'tags: ["v*"]' in triggers
    assert "workflow_dispatch:" in triggers
    assert "pull_request" not in triggers
    assert "branches:" not in triggers


def test_linux_release_ci_uses_portable_wheels_and_a_clean_ubuntu_smoke_test() -> None:
    jobs = _jobs()
    tag_or_manual = "if: github.event_name == 'push' || inputs.linux"

    vulkan_job = jobs["vulkan-wheel"]
    assert 'python: ["3.11", "3.12", "3.13"]' in vulkan_job
    assert "image: python:${{ matrix.python }}-bookworm" in vulkan_job
    assert "-DGGML_NATIVE=OFF" in vulkan_job
    assert "Vulkan-Headers/tar.gz/v1.3.280" in vulkan_job
    assert "717b49c52dbd37c78cf2f7f0fc715292c42e74841219e6cca918cd293ad5dce4" in vulkan_job
    assert "-DCMAKE_INSTALL_PREFIX=/usr/local" in vulkan_job
    assert "cmake --install /tmp/vulkan-headers-build" in vulkan_job
    assert "-DVulkan_INCLUDE_DIR=/usr/local/include" in vulkan_job
    assert "pywhispercpp-*.whl" in vulkan_job
    assert tag_or_manual in vulkan_job

    deb_job = jobs["deb-package"]
    assert "image: python:3.13-bookworm" in deb_job
    assert "needs: [vulkan-wheel]" in deb_job
    assert "pattern: vulkan-wheel-py*" in deb_job
    assert "python packaging/deb/build_deb.py" in deb_job
    assert "dist/viska_*_amd64.deb" in deb_job

    smoke_job = jobs["ubuntu-package-smoke"]
    assert "image: ubuntu:24.04" in smoke_job
    assert "needs: [deb-package]" in smoke_job
    assert "--no-install-recommends" in smoke_job
    assert "ca-certificates curl" in smoke_job
    assert "/usr/bin/viska --version" in smoke_job
    assert "ggml-tiny-q5_1.bin" in smoke_job
    assert "'use_gpu': False" in smoke_job
    assert "mesa-vulkan-drivers" not in smoke_job
    assert "vulkan-tools" not in smoke_job

    debian_smoke_job = jobs["debian-package-smoke"]
    assert "image: debian:12" in debian_smoke_job
    assert "needs: [deb-package]" in debian_smoke_job
    assert "/usr/bin/viska --version" in debian_smoke_job
    assert "ggml-tiny-q5_1.bin" in debian_smoke_job
    assert "'use_gpu': False" in debian_smoke_job


def test_arch_release_ci_builds_and_smoke_tests_the_binary_package() -> None:
    jobs = _jobs()

    package_job = jobs["arch-package"]
    assert "image: archlinux:base-devel" in package_job
    assert "python -m build --wheel --no-isolation" in package_job
    assert "makepkg --nodeps --noconfirm" in package_job
    assert "dist/arch/viska-*-x86_64.pkg.tar.zst" in package_job
    assert "if: github.event_name == 'push' || inputs.linux" in package_job

    smoke_job = jobs["arch-package-smoke"]
    assert "image: archlinux:base-devel" in smoke_job
    assert "needs: [arch-package]" in smoke_job
    assert "pacman -U --noconfirm --needed dist/arch/viska-*-x86_64.pkg.tar.zst" in smoke_job
    assert "/usr/bin/viska --version" in smoke_job
    assert "QT_QPA_PLATFORM=offscreen" in smoke_job
    assert "ggml-tiny-q5_1.bin" in smoke_job
    assert "'use_gpu': False" in smoke_job


def test_windows_preview_stays_manual() -> None:
    windows_job = _jobs()["windows-preview"]

    assert "if: github.event_name == 'workflow_dispatch' && inputs.windows" in windows_job
    assert "runs-on: windows-latest" in windows_job
    assert "refs/tags" not in windows_job
    assert "github.event_name == 'push'" not in windows_job


def test_windows_shell_preflight_precedes_expensive_build_dependencies() -> None:
    windows_job = _jobs()["windows-preview"]
    assert windows_job.index("choco install python311") < windows_job.index(
        "packaging/windows/test_process_helpers.ps1"
    ) < windows_job.index("-m pip install")
    artifacts = windows_job.split("actions/upload-artifact", 1)[1]
    assert "dist/windows/Viska-windows-x64.zip" in artifacts
    assert "dist/windows/Viska/\n" not in artifacts
