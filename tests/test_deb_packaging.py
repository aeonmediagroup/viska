"""Regression coverage for the amd64 Debian package and CPython wheel selection."""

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
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        return {
            member.name.lstrip("./"): tar.extractfile(member).read()
            for member in tar.getmembers()
            if member.isfile()
        }


def _write_vulkan_wheel(
    path: Path, *, include_vulkan: bool = True, include_extension: bool = True
) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("pywhispercpp/libggml.so", "test")
        archive.writestr("pywhispercpp/libggml-base.so", "test")
        archive.writestr("pywhispercpp/libggml-cpu.so", "test")
        if include_vulkan:
            archive.writestr("pywhispercpp/libggml-vulkan.so", "test")
        archive.writestr("pywhispercpp/libwhisper.so", "test")
        if include_extension:
            archive.writestr(
                "pywhispercpp/_pywhispercpp.cpython-313-x86_64-linux-gnu.so", "test"
            )


def _fake_python_script() -> str:
    return (
        "#!/bin/sh\n"
        'if [ "$1" = "-m" ]; then\n'
        '  printf "%s\\n" "$*" >> "$(dirname "$0")/pip.log"\n'
        '  case "$*" in\n'
        '    *"[stt,vad]") [ -z "$VISKA_TEST_FAIL_CPU_WHEEL" ] || exit 1 ;;\n'
        "  esac\n"
        "  exit 0\n"
        "fi\n"
        "script=$(cat)\n"
        'case "$script" in\n'
        '*version_info*) echo "$VISKA_TEST_PYTHON_TAG" ;;\n'
        "esac\n"
    )


def _run_postinst(
    postinst: bytes, install_root: Path, python_tag: str
) -> subprocess.CompletedProcess:
    bin_dir = install_root / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    (install_root / "venv" / ".viska-deps").write_text(_load_builder().DEPS_MARKER)
    python = bin_dir / "python"
    python.write_text(_fake_python_script())
    python.chmod(0o755)
    script = install_root.parent / "postinst"
    script.write_bytes(postinst.replace(b"/opt/viska", str(install_root).encode()))
    return subprocess.run(
        ["sh", str(script), "configure"],
        capture_output=True,
        check=False,
        text=True,
        env={"PATH": "/usr/bin:/bin", "VISKA_TEST_PYTHON_TAG": python_tag},
    )


def _run_fresh_postinst(
    postinst: bytes, install_root: Path, python_tag: str, *, fail_cpu_wheel: bool = False
) -> subprocess.CompletedProcess:
    fake_bin = install_root.parent / "fake-bin"
    fake_bin.mkdir(parents=True)
    fake_python = fake_bin / "fake-python"
    fake_python.write_text(_fake_python_script())
    fake_python.chmod(0o755)
    python3 = fake_bin / "python3"
    python3.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then\n'
        '  mkdir -p "$3/bin"\n'
        '  cp "$VISKA_TEST_FAKE_PYTHON" "$3/bin/python"\n'
        '  chmod +x "$3/bin/python"\n'
        "fi\n"
    )
    python3.chmod(0o755)
    script = install_root.parent / "postinst"
    script.write_bytes(postinst.replace(b"/opt/viska", str(install_root).encode()))
    return subprocess.run(
        ["sh", str(script), "configure"],
        capture_output=True,
        check=False,
        text=True,
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "VISKA_TEST_FAKE_PYTHON": str(fake_python),
            "VISKA_TEST_PYTHON_TAG": python_tag,
            "VISKA_TEST_FAIL_CPU_WHEEL": "1" if fail_cpu_wheel else "",
        },
    )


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
        "linux/60-viska-uinput.rules",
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
    vulkan_wheels = [
        tmp_path / f"pywhispercpp-1.5.0-{tag}-{tag}-linux_x86_64.whl"
        for tag in ("cp311", "cp312", "cp313")
    ]
    for vulkan in vulkan_wheels:
        _write_vulkan_wheel(vulkan)

    monkeypatch.setattr(
        sys,
        "argv",
        [str(BUILD_SCRIPT), str(wheel), "--vulkan-wheel", *map(str, vulkan_wheels)],
    )
    assert builder.main() == 0

    deb = repo / "dist" / "viska_0.5.52_amd64.deb"
    ar_members = _ar_members(deb.read_bytes())
    control = _tar_members(ar_members["control.tar.gz"])
    data = _tar_members(ar_members["data.tar.xz"])

    assert b"Version: 0.5.52" in control["control"]
    assert b"Architecture: amd64" in control["control"]
    assert b"libvulkan1" in control["control"]
    assert b"libgomp1" in control["control"]
    for qt_library in (b"libegl1", b"libxkbcommon0", b"libglib2.0-0", b"libxcb-cursor0"):
        assert qt_library in control["control"]
    assert b"mesa-vulkan-drivers" in control["control"]
    description = control["control"].decode("utf-8").split("Description:", 1)[1]
    assert all(line.startswith(" ") for line in description.splitlines() if line)
    assert b"wl-clipboard" in control["control"]
    assert b"[stt,vad]" in control["postinst"]
    assert b"select_matching_vulkan_wheel" in control["postinst"]
    assert b"keeping the standard CPU runtime" in control["postinst"]
    assert b"[linux]" in control["postinst"]
    assert set(data) >= {
        "opt/viska/viska-0.5.52-py3-none-any.whl",
        *(f"opt/viska/{vulkan.name}" for vulkan in vulkan_wheels),
        "usr/bin/viska",
        "usr/bin/viska-gpu-setup",
        "usr/share/applications/se.idealvision.viska.desktop",
        "usr/share/metainfo/se.idealvision.viska.metainfo.xml",
        "usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.png",
        "usr/share/doc/viska/copyright",
        "usr/lib/udev/rules.d/60-viska-uinput.rules",
    }
    assert b'TAG+="uaccess"' in data["usr/lib/udev/rules.d/60-viska-uinput.rules"]
    assert b"udevadm trigger --action=change --sysname-match=uinput" in control["postinst"]
    desktop = data["usr/share/applications/se.idealvision.viska.desktop"]
    assert b"Icon=se.idealvision.viska.anslag\n" in desktop
    icons = "usr/share/icons/hicolor/256x256/apps/"
    assert data[icons + "se.idealvision.viska.anslag.png"] == (
        data[icons + "se.idealvision.viska.png"]
    )
    # A replaced hicolor icon needs a forced cache rebuild or the old icon lingers.
    assert b"gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor" in control["postinst"]
    assert b"gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor" in control["postrm"]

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
    postinst_shell_check = subprocess.run(
        ["sh", "-n"], input=control["postinst"], capture_output=True, check=False
    )
    assert postinst_shell_check.returncode == 0, postinst_shell_check.stderr.decode()

    for tag in ("cp311", "cp312", "cp313"):
        result = _run_postinst(control["postinst"], tmp_path / tag / "opt" / "viska", tag)
        assert result.returncode == 0, result.stderr
        pip_log = (tmp_path / tag / "opt" / "viska" / "venv" / "bin" / "pip.log").read_text()
        selected = f"pywhispercpp-1.5.0-{tag}-{tag}-linux_x86_64.whl"
        assert pip_log.count(selected) == 1
        assert "--force-reinstall" in pip_log

    unsupported = _run_postinst(
        control["postinst"], tmp_path / "cp314" / "opt" / "viska", "cp314"
    )
    assert unsupported.returncode == 0
    assert "keeping the standard CPU runtime" in unsupported.stderr
    unsupported_log = (
        tmp_path / "cp314" / "opt" / "viska" / "venv" / "bin" / "pip.log"
    ).read_text()
    assert "--force-reinstall" not in unsupported_log

    fresh = _run_fresh_postinst(control["postinst"], tmp_path / "fresh" / "opt" / "viska", "cp312")
    assert fresh.returncode == 0, fresh.stderr
    fresh_log = (tmp_path / "fresh" / "opt" / "viska" / "venv" / "bin" / "pip.log").read_text()
    assert "--only-binary=pywhispercpp" in fresh_log
    assert fresh_log.index("[linux]") < fresh_log.rindex("--force-reinstall")
    assert fresh_log.count("pywhispercpp-1.5.0-cp312-cp312-linux_x86_64.whl") == 2

    fresh_unsupported = _run_fresh_postinst(
        control["postinst"], tmp_path / "fresh-cp314" / "opt" / "viska", "cp314",
        fail_cpu_wheel=True,
    )
    assert fresh_unsupported.returncode != 0
    assert "keeping the standard CPU runtime" in fresh_unsupported.stderr


def test_debian_builder_rejects_incompatible_vulkan_wheels(tmp_path) -> None:
    builder = _load_builder()
    wrong_abi = tmp_path / "pywhispercpp-1.5.0-cp311-cp312-linux_x86_64.whl"
    _write_vulkan_wheel(wrong_abi)
    missing_vulkan = tmp_path / "pywhispercpp-1.5.0-cp313-cp313-linux_x86_64.whl"
    _write_vulkan_wheel(missing_vulkan, include_vulkan=False)
    missing_extension = tmp_path / "pywhispercpp-1.5.0-cp312-cp312-linux_x86_64.whl"
    _write_vulkan_wheel(missing_extension, include_extension=False)
    duplicate = tmp_path / "pywhispercpp-1.5.1-cp311-cp311-linux_x86_64.whl"
    _write_vulkan_wheel(duplicate)

    with pytest.raises(ValueError, match="exact CPython"):
        builder.validate_vulkan_wheel(wrong_abi)
    with pytest.raises(ValueError, match="libggml-vulkan"):
        builder.validate_vulkan_wheel(missing_vulkan)
    with pytest.raises(ValueError, match="native extension"):
        builder.validate_vulkan_wheel(missing_extension)
    with pytest.raises(ValueError, match="Duplicate Vulkan wheel"):
        builder.vulkan_wheel_paths([duplicate, duplicate])
