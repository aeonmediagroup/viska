"""Regression coverage for the architecture-independent Debian package."""

from __future__ import annotations

import importlib.util
import io
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Debian packaging test")

ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = ROOT / "packaging" / "deb" / "build_deb.py"


def _load_builder():
    spec = importlib.util.spec_from_file_location("viska_deb_builder", BUILD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ar_members(deb: bytes) -> dict[str, bytes]:
    assert deb.startswith(b"!<arch>\n")
    members: dict[str, bytes] = {}
    offset = 8
    while offset < len(deb):
        header = deb[offset : offset + 60]
        name = header[:16].decode("ascii").strip().rstrip("/")
        size = int(header[48:58])
        start = offset + 60
        members[name] = deb[start : start + size]
        offset = start + size + size % 2
    return members


def _tar_members(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {
            member.name.lstrip("./"): tar.extractfile(member).read()
            for member in tar.getmembers()
            if member.isfile()
        }


def test_debian_metadata_tracks_the_current_release() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = pyproject["project"]["version"]
    metadata = (ROOT / "packaging" / "se.idealvision.viska.metainfo.xml").read_text(
        encoding="utf-8"
    )
    deb_readme = (ROOT / "packaging" / "deb" / "README.md").read_text(encoding="utf-8")

    assert f'<release version="{version}"' in metadata
    assert "bundled English and Swedish proofreading prompts" in deb_readme
    assert "automatic proofreading" in deb_readme


def test_debian_builder_packages_the_release_wheel_and_desktop_assets(
    monkeypatch, tmp_path
) -> None:
    builder = _load_builder()
    repo = tmp_path / "repo"
    packaging = repo / "packaging"
    (packaging / "icons").mkdir(parents=True)
    (packaging / "deb").mkdir()
    (repo / "dist").mkdir()
    (repo / "pyproject.toml").write_text('[project]\nversion = "0.5.52"\n')
    for relative in (
        "se.idealvision.viska.desktop",
        "se.idealvision.viska.metainfo.xml",
        "icons/se.idealvision.viska.png",
    ):
        source = ROOT / "packaging" / relative
        target = packaging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())

    wheel = tmp_path / "viska-0.5.52-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("viska/core/proofread/prompts/en.json", '{"light": "English"}')
        archive.writestr("viska/core/proofread/prompts/sv.json", '{"light": "Svenska"}')

    monkeypatch.setattr(builder, "REPO", repo)
    vulkan = tmp_path / "pywhispercpp-1.4.1-viska-vulkan-linux_x86_64.whl"
    with zipfile.ZipFile(vulkan, "w") as archive:
        archive.writestr("pywhispercpp/libggml-vulkan.so", "test")

    monkeypatch.setattr(sys, "argv", [str(BUILD_SCRIPT), str(wheel), "--vulkan-wheel", str(vulkan)])
    assert builder.main() == 0

    deb = repo / "dist" / "viska_0.5.52_amd64.deb"
    ar_members = _ar_members(deb.read_bytes())
    control = _tar_members(ar_members["control.tar.gz"])
    data = _tar_members(ar_members["data.tar.gz"])

    assert b"Version: 0.5.52" in control["control"]
    assert b"Architecture: amd64" in control["control"]
    assert b"libvulkan1" in control["control"]
    assert b"mesa-vulkan-drivers" in control["control"]
    description = control["control"].decode("utf-8").split("Description:", 1)[1]
    assert all(line.startswith(" ") for line in description.splitlines() if line)
    assert b"wl-clipboard" in control["control"]
    assert b"[stt,vad]" in control["postinst"]
    assert b"bundled Vulkan whisper.cpp runtime" in control["postinst"]
    assert b"[linux]" in control["postinst"]
    assert set(data) >= {
        "opt/viska/viska-0.5.52-py3-none-any.whl",
        "opt/viska/pywhispercpp-1.4.1-viska-vulkan-linux_x86_64.whl",
        "usr/bin/viska",
        "usr/bin/viska-gpu-setup",
        "usr/share/applications/se.idealvision.viska.desktop",
        "usr/share/metainfo/se.idealvision.viska.metainfo.xml",
        "usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.png",
        "usr/share/doc/viska/copyright",
    }

    with zipfile.ZipFile(io.BytesIO(data["opt/viska/viska-0.5.52-py3-none-any.whl"])) as archive:
        assert set(archive.namelist()) >= {
            "viska/core/proofread/prompts/en.json",
            "viska/core/proofread/prompts/sv.json",
        }

    launcher = data["usr/bin/viska"]
    assert b"nvidia/cublas/lib" in launcher
    assert b"nvidia/cudnn/lib" in launcher
    assert b"LD_LIBRARY_PATH" in launcher

    helper = data["usr/bin/viska-gpu-setup"]
    assert b"status|install" in helper
    assert b"$wheel[cuda]" in helper
    assert b"acceleration_runtime --json --require-cuda" in helper
    assert b"set_cuda_paths" in helper
    assert b"sudo viska-gpu-setup install" in helper
    assert b"apt" not in helper and b"nvidia-driver" not in helper
    shell_check = subprocess.run(["sh", "-n"], input=helper, capture_output=True, check=False)
    assert shell_check.returncode == 0, shell_check.stderr.decode()
