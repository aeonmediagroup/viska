"""Exercise package validation without requiring a Windows build host."""

import hashlib
import runpy
import zipfile

import pytest


def test_missing_native_bundle_is_rejected(tmp_path):
    build = runpy.run_path("packaging/windows/build_windows.py")
    with pytest.raises(SystemExit, match="incomplete"):
        build["verify_bundle"](tmp_path)


def test_native_wheel_inventory_requires_top_level_extension_and_cpu_dlls():
    build = runpy.run_path("packaging/windows/build_windows.py")
    inventory = build["pywhispercpp_native_files"]

    files = [
        "_pywhispercpp.cp311-win_amd64.pyd",
        "whisper.dll",
        "ggml.dll",
        "ggml-base.dll",
        "ggml-cpu.dll",
        "pywhispercpp/model.py",
    ]
    assert inventory(files) == sorted(files[:5])


def test_native_runtime_check_imports_top_level_extension_before_freezing(monkeypatch):
    build = runpy.run_path("packaging/windows/build_windows.py")
    checked = build["verify_pywhispercpp_runtime"]

    class Distribution:
        files = ["_pywhispercpp.cp311-win_amd64.pyd", "whisper.dll", "ggml-cpu.dll"]

    imported: list[str] = []
    monkeypatch.setattr(
        checked.__globals__["importlib"].metadata,
        "distribution",
        lambda _: Distribution(),
    )
    monkeypatch.setattr(
        checked.__globals__["importlib"], "import_module", lambda name: imported.append(name)
    )
    checked()

    assert imported == ["pywhispercpp.model", "_pywhispercpp"]


def test_complete_bundle_accepts_the_actual_json_prompt_format(tmp_path):
    build = runpy.run_path("packaging/windows/build_windows.py")
    files = [
        "Viska.exe", "_internal/viska/ui/Main.qml", "_internal/viska/data/models.json",
        "_internal/viska/data/silero_vad.onnx",
        "_internal/ffmpeg/ffmpeg.exe", "_internal/ffmpeg/LICENSE.txt",
        "_internal/ffmpeg/FFMPEG-SOURCE-NOTICE.txt", "_internal/qwindows.dll",
        "_internal/QtQuick/qtquick2plugin.dll", "_internal/onnxruntime.dll",
        "_internal/_pywhispercpp.cp311-win_amd64.pyd", "_internal/whisper.dll",
        "_internal/ggml-cpu.dll", "_internal/libportaudio64bit.dll",
        "_internal/ctranslate2/_ext.cp311-win_amd64.pyd",
        "_internal/av/_core.cp311-win_amd64.pyd",
        "_internal/viska/core/proofread/prompts/en.json",
        "_internal/viska/core/proofread/prompts/sv.json",
    ]
    for name in files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    build["verify_bundle"](tmp_path)
    (tmp_path / "_internal/viska/core/proofread/prompts/sv.json").unlink()
    with pytest.raises(SystemExit, match="proofreading prompts"):
        build["verify_bundle"](tmp_path)


def test_ffmpeg_checksum_failure_never_installs_executable(tmp_path, monkeypatch):
    build = runpy.run_path("packaging/windows/build_windows.py")
    function = build["bundle_ffmpeg"]
    monkeypatch.setitem(function.__globals__, "WORK", tmp_path)
    monkeypatch.setattr(
        function.__globals__["urllib"].request,
        "urlretrieve",
        lambda url, path: path.write_bytes(b"not the pinned package"),
    )
    with pytest.raises(SystemExit, match="checksum mismatch"):
        function(tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()


def test_ffmpeg_bundle_contains_license_and_source_notice(tmp_path, monkeypatch):
    build = runpy.run_path("packaging/windows/build_windows.py")
    function = build["bundle_ffmpeg"]
    source_zip = tmp_path / "fixture.zip"
    with zipfile.ZipFile(source_zip, "w") as archive:
        archive.writestr("ffmpeg/bin/ffmpeg.exe", b"test executable")
        archive.writestr("ffmpeg/LICENSE.txt", "Test license")
    data = source_zip.read_bytes()
    monkeypatch.setitem(function.__globals__, "WORK", tmp_path)
    monkeypatch.setitem(function.__globals__, "FFMPEG_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(
        function.__globals__["urllib"].request,
        "urlretrieve",
        lambda url, path: path.write_bytes(data),
    )
    function(tmp_path / "bundle")
    output = tmp_path / "bundle" / "_internal" / "ffmpeg"
    assert (output / "ffmpeg.exe").read_bytes() == b"test executable"
    assert (output / "LICENSE.txt").read_text() == "Test license"
    assert "https://github.com/FFmpeg/FFmpeg" in (
        output / "FFMPEG-SOURCE-NOTICE.txt"
    ).read_text()
