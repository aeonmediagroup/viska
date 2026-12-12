"""Static contracts for the self-contained Arch Linux release package."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ARCH = ROOT / "packaging" / "arch"


def test_arch_package_metadata_and_payload_contract() -> None:
    pkgbuild = (ARCH / "PKGBUILD").read_text(encoding="utf-8")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]

    assert f"pkgver={version}" in pkgbuild
    assert "arch=('x86_64')" in pkgbuild
    assert "install=viska.install" in pkgbuild
    assert "options=('!debug' '!strip')" in pkgbuild
    assert "'python>=3.14'" in pkgbuild
    assert "'python<3.15'" in pkgbuild
    assert '"${pkgdir}/opt/viska/venv"' in pkgbuild
    assert "--no-index" in pkgbuild
    assert '--find-links "${srcdir}/wheelhouse"' in pkgbuild
    assert "--only-binary pywhispercpp" in pkgbuild
    assert "--no-binary pywhispercpp" not in pkgbuild
    assert "GGML_NATIVE=OFF" not in pkgbuild
    assert "usr/bin/viska" in pkgbuild
    assert "usr/share/applications/se.idealvision.viska.desktop" in pkgbuild
    assert "usr/share/metainfo/se.idealvision.viska.metainfo.xml" in pkgbuild
    assert "usr/lib/udev/rules.d/60-viska-uinput.rules" in pkgbuild
    assert "usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.png" in pkgbuild
    assert "usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.anslag.png" in pkgbuild
    assert "viska-gpu-setup" not in pkgbuild
    # makepkg defines srcdir only while running build/package functions. A
    # global expansion silently becomes /wheelhouse and fails as non-root.
    assert '_wheel="${srcdir}' not in pkgbuild
    assert '_wheelhouse="${srcdir}' not in pkgbuild
    assert 'mkdir -p "${srcdir}/wheelhouse"' in pkgbuild
    for dependency in (
        "'dbus'",
        "'fontconfig'",
        "'libsecret'",
        "'libxkbcommon-x11'",
        "'xcb-util-cursor'",
        "'desktop-file-utils'",
        "'hicolor-icon-theme'",
    ):
        assert dependency in pkgbuild


def test_arch_package_relocates_only_shebang_scripts_and_normalizes_venv_config() -> None:
    pkgbuild = (ARCH / "PKGBUILD").read_text(encoding="utf-8")

    assert 'head -c 2 "${script}"' in pkgbuild
    assert "[ \"$(head -c 2 \"${script}\")\" = '#!' ]" in pkgbuild
    assert '"${pkgdir}/opt/viska/venv/pyvenv.cfg"' in pkgbuild
    assert (
        'sed -i "s|${pkgdir}/opt/viska/venv|/opt/viska/venv|g" '
        '"${pkgdir}/opt/viska/venv/bin/"*'
    ) not in pkgbuild


def test_arch_package_has_only_safe_desktop_cache_hooks() -> None:
    install_script = (ARCH / "viska.install").read_text(encoding="utf-8")

    assert "update-desktop-database" in install_script
    assert "gtk-update-icon-cache" in install_script
    # In-place icon replacement leaves the hicolor mtime alone: force the rebuild.
    assert install_script.count("gtk-update-icon-cache -q -f -t") == 2
    for forbidden in ("pacman", "pip", "curl", "wget", "git", "make", "cmake", "gcc"):
        assert forbidden not in install_script


@pytest.mark.skipif(sys.platform == "win32", reason="Arch Bash syntax is checked by POSIX CI")
def test_arch_package_shell_syntax() -> None:
    pkgbuild = ARCH / "PKGBUILD"
    result = subprocess.run(
        ["bash", "-n", str(pkgbuild)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_arch_package_official_wayland_dependencies() -> None:
    pkgbuild = ARCH / "PKGBUILD"
    text = pkgbuild.read_text(encoding="utf-8")
    readme = (ARCH / "README.md").read_text(encoding="utf-8")

    for dependency in (
        "xdg-desktop-portal",
        "xdg-desktop-portal-hyprland",
        "wl-clipboard",
        "wtype",
        "ydotool",
        "pipewire",
        "ffmpeg",
    ):
        assert dependency in text
    assert "official Arch package" in readme
    assert "pacman -U" in readme
