"""Regression tests for the short-path Windows pywhispercpp build helper."""

from __future__ import annotations

import importlib.util
import io
import shlex
import tarfile
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "viska_windows_whisper_runtime", Path("packaging/windows/build_whisper_runtime.py")
)
assert _SPEC is not None and _SPEC.loader is not None
runtime = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runtime)


def _tar(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))


def test_pinned_sdist_checksum_rejects_unexpected_download(tmp_path, monkeypatch) -> None:
    def fake_download(_url: str, destination: Path) -> None:
        destination.write_bytes(b"not the pinned sdist")

    monkeypatch.setattr(runtime.urllib.request, "urlretrieve", fake_download)
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        runtime.download_pinned_sdist(tmp_path / "runtime.tar.gz")


def test_safe_extract_rejects_archive_traversal(tmp_path) -> None:
    archive = tmp_path / "unsafe.tar.gz"
    _tar(archive, {"../outside.txt": b"no"})

    with pytest.raises(RuntimeError, match="Unsafe"):
        runtime.extract_sdist(archive, tmp_path / "output")


def test_safe_extract_returns_expected_source_root(tmp_path) -> None:
    archive = tmp_path / "safe.tar.gz"
    _tar(archive, {f"{runtime.SOURCE_DIR_NAME}/setup.py": b"pass"})

    assert runtime.extract_sdist(archive, tmp_path / "output") == (
        tmp_path / "output" / runtime.SOURCE_DIR_NAME
    )


def test_build_environment_filters_ci_tokens_and_keeps_baseline_flags() -> None:
    environment = runtime.build_environment(
        {
            "PATH": "C:\\Windows",
            "SYSTEMROOT": "C:\\Windows",
            "CI_JOB_TOKEN": "do-not-pass",
            "SECRET_VALUE": "do-not-pass",
        }
    )

    assert environment["PATH"].startswith(runtime.sysconfig.get_path("scripts"))
    assert environment["PATH"].endswith("C:\\Windows")
    assert environment["CMAKE_BUILD_PARALLEL_LEVEL"] == "2"
    assert "GGML_AVX2=OFF" in environment["CMAKE_ARGS"]
    assert "CI_JOB_TOKEN" not in environment and "SECRET_VALUE" not in environment


def test_cmake_python_argument_preserves_unicode_windows_path_with_spaces(monkeypatch) -> None:
    monkeypatch.setattr(runtime.sys, "executable", r"C:\Program Files\Python åäö\python.exe")

    arguments = shlex.split(runtime.build_environment({"PATH": "C:\\Windows"})["CMAKE_ARGS"])

    assert "-DPython_EXECUTABLE=C:/Program Files/Python åäö/python.exe" in arguments


def test_install_uses_local_source_and_no_cache(tmp_path, monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs) -> None:
        captured["command"] = command
        captured.update(kwargs)

    monkeypatch.setattr(runtime.subprocess, "run", fake_run)
    runtime.install_from_source(tmp_path, {"PATH": "C:\\Windows", "CI_JOB_TOKEN": "secret"})

    command = captured["command"]
    assert "--no-build-isolation" in command and "--no-cache-dir" in command
    assert "--no-deps" in command and str(tmp_path) in command
    assert captured["cwd"] == tmp_path
    assert "CI_JOB_TOKEN" not in captured["env"]


def test_runtime_probe_imports_top_level_extension_and_prints_metadata(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs) -> None:
        captured["command"] = command
        captured.update(kwargs)

    monkeypatch.setattr(runtime.subprocess, "run", fake_run)
    runtime.verify_installed_runtime({"PATH": "C:\\Windows"})

    command = captured["command"]
    assert command[:2] == [runtime.sys.executable, "-c"]
    assert "import_module('pywhispercpp.model'); import_module('_pywhispercpp')" in command[2]
    assert "pywhispercpp native inventory" in command[2]


def test_short_path_uses_the_windows_build_root(tmp_path) -> None:
    work = runtime.create_short_build_dir(tmp_path / "v")
    try:
        assert work.parent == tmp_path / "v"
        assert work.name.startswith("pw-")
    finally:
        work.rmdir()
