"""Build the unsigned per-user Windows x64 installer and portable zip archive."""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = Path(__file__).with_name("viska.spec")
DIST = ROOT / "dist" / "windows"
WORK = ROOT / "build" / "windows"
PYINSTALLER_WORK = WORK / "pyinstaller"
SOURCE_ICON = ROOT / "packaging" / "icons" / "se.idealvision.viska.png"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
FFMPEG_ARCHIVE = ROOT / "packaging" / "windows" / "assets" / "viska-ffmpeg-n9.0.2-win64-lgpl.zip"
FFMPEG_SHA256 = "4bc358b05d7d8cb7fe17bf073312c5a2e93e5da4ef350f36a5044cc4f8194a5b"
FFMPEG_LICENSE = "LICENSE.txt"
FFMPEG_SOURCE_NOTICE = """FFmpeg source notice

This package includes ffmpeg.exe from the BtbN FFmpeg Builds LGPL static
Windows x64 asset ffmpeg-n9.0-latest-win64-lgpl-9.0.zip, downloaded on
2026-09-23. The original archive SHA-256 is
424298f2283c9cd090d63725b89c8f494dd4a377b322a4bb48ef500ee5cf3fd3.
The executable SHA-256 is
4dddb8aa71bbb56ace4f25ec062f9270c7933dcf1b5a97fc308c6dd8474f3112.
Its distributed LICENSE.txt is included alongside ffmpeg.exe. The release
and BtbN build instructions are at:
https://github.com/BtbN/FFmpeg-Builds/releases/tag/latest
https://github.com/BtbN/FFmpeg-Builds
The upstream FFmpeg source revision is a5923073bf:
https://github.com/FFmpeg/FFmpeg/tree/a5923073bf
"""


def write_windows_icon(destination: Path) -> None:
    """Generate a real multi-resolution ICO from the shared source artwork."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit('Install the Windows build extra: pip install "viska[windows]"') from exc
    with Image.open(SOURCE_ICON) as source:
        sizes = [(size, size) for size in ICON_SIZES]
        source.convert("RGBA").save(destination, format="ICO", sizes=sizes)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def pywhispercpp_native_files(files: object) -> list[str]:
    """Return the root extension and shared CPU libraries recorded by wheel metadata."""
    return sorted(
        Path(str(file)).name
        for file in files or ()
        if Path(str(file)).suffix.lower() in {".pyd", ".dll"}
        and (
            Path(str(file)).name.lower().startswith("_pywhispercpp")
            or Path(str(file)).name.lower().startswith("whisper")
            or Path(str(file)).name.lower().startswith("ggml")
        )
    )


def verify_pywhispercpp_runtime() -> None:
    """Prove the just-built native extension imports before freezing the app."""
    files = pywhispercpp_native_files(importlib.metadata.distribution("pywhispercpp").files)
    needed = ("_pywhispercpp", "whisper", "ggml")
    missing = [name for name in needed if not any(file.lower().startswith(name) for file in files)]
    if missing:
        raise SystemExit("pywhispercpp wheel lacks native files: " + ", ".join(missing))
    try:
        importlib.import_module("pywhispercpp.model")
        importlib.import_module("_pywhispercpp")
    except Exception as exc:
        raise SystemExit(f"pywhispercpp native import failed: {type(exc).__name__}") from exc
    print("pywhispercpp native inventory: " + ", ".join(files))


def verify_ct2_runtime() -> None:
    """Fail the build before freezing if Windows CT2 cannot import."""
    from viska.core.engines.fasterwhisper import prepare_windows_av_dlls

    prepare_windows_av_dlls()
    for module in ("av", "ctranslate2", "faster_whisper"):
        try:
            importlib.import_module(module)
        except Exception as exc:
            raise SystemExit(f"CT2 runtime import failed: {module}: {exc!r}") from exc


def bundle_ffmpeg(bundle: Path) -> None:
    """Bundle the pinned LGPL FFmpeg executable and its distributed license."""
    actual = _sha256(FFMPEG_ARCHIVE)
    if actual != FFMPEG_SHA256:
        raise SystemExit(f"FFmpeg checksum mismatch: expected {FFMPEG_SHA256}, got {actual}")
    with zipfile.ZipFile(FFMPEG_ARCHIVE) as extracted:
        executable = next(
            (name for name in extracted.namelist() if name.endswith("ffmpeg.exe")), None
        )
        license_file = next(
            (name for name in extracted.namelist() if name.endswith(FFMPEG_LICENSE)), None
        )
        if executable is None or license_file is None:
            raise SystemExit("The pinned FFmpeg archive lacks ffmpeg.exe or its license.")
        destination = bundle / "_internal" / "ffmpeg"
        destination.mkdir(parents=True, exist_ok=True)
        ffmpeg = destination / "ffmpeg.exe"
        with extracted.open(executable) as source, ffmpeg.open("wb") as target:
            shutil.copyfileobj(source, target)
        license_destination = destination / FFMPEG_LICENSE
        with extracted.open(license_file) as source, license_destination.open("wb") as target:
            shutil.copyfileobj(source, target)
        notice = destination / "FFMPEG-SOURCE-NOTICE.txt"
        notice.write_text(FFMPEG_SOURCE_NOTICE, encoding="utf-8")


def verify_bundle(bundle: Path) -> None:
    """Fail before archiving when frozen QML, Qt and native runtime files are absent."""
    if any(bundle.glob("**/[Aa][Vv][Ii][Cc][Aa][Pp]32.dll")):
        raise SystemExit("Frozen Windows bundle contains the CI-only AVICAP32.dll substitute.")
    required = (
        bundle / "Viska.exe",
        bundle / "_internal" / "viska" / "ui" / "Main.qml",
        bundle / "_internal" / "viska" / "data" / "models.json",
        bundle / "_internal" / "viska" / "data" / "silero_vad.onnx",
        bundle / "_internal" / "ffmpeg" / "ffmpeg.exe",
        bundle / "_internal" / "ffmpeg" / FFMPEG_LICENSE,
        bundle / "_internal" / "ffmpeg" / "FFMPEG-SOURCE-NOTICE.txt",
    )
    missing = [str(path) for path in required if not path.is_file()]
    for pattern, description in (
        ("**/qwindows.dll", "Qt Windows platform plugin"),
        ("**/QtQuick/**/qtquick*.dll", "Qt Quick QML plugin"),
        ("**/onnxruntime*.dll", "ONNX Runtime native library"),
        ("**/_pywhispercpp*.pyd", "pywhispercpp native module"),
        ("**/whisper*.dll", "Whisper CPU runtime"),
        ("**/ggml*.dll", "GGML CPU runtime"),
        ("**/libportaudio*.dll", "PortAudio runtime"),
        ("**/ctranslate2/*.pyd", "CTranslate2 native module"),
        ("**/av/*.pyd", "PyAV native module"),
        ("**/sherpa_onnx/**/*sherpa*.pyd", "sherpa-onnx native module"),
    ):
        if not any(bundle.glob(pattern)):
            missing.append(description)
    if missing:
        raise SystemExit("Frozen Windows bundle is incomplete: " + ", ".join(missing))
    prompts = bundle / "_internal" / "viska" / "core" / "proofread" / "prompts"
    if not all((prompts / f"{language}.json").is_file() for language in ("en", "sv")):
        raise SystemExit("Frozen Windows bundle is incomplete: proofreading prompts")


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("The Windows preview must be built on Windows.")
    verify_pywhispercpp_runtime()
    verify_ct2_runtime()
    try:
        import PyInstaller.__main__
    except ImportError as exc:
        raise SystemExit('Install the build dependency: pip install "pyinstaller>=6.14"') from exc
    from viska.core.i18n import I18N_DIR, compile_translations

    # The frozen app does not ship Qt's developer tools. Compile the committed
    # translation sources before PyInstaller snapshots viska/data.
    if not compile_translations(I18N_DIR):
        raise SystemExit("Could not compile the bundled translations with pyside6-lrelease.")

    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    write_windows_icon(WORK / "viska.ico")
    PyInstaller.__main__.run(
        [
            str(SPEC),
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST),
            "--workpath",
            str(PYINSTALLER_WORK),
        ]
    )
    folder = DIST / "Viska"
    executable = folder / "Viska.exe"
    if not executable.is_file():
        raise SystemExit(f"Build completed without the expected executable: {executable}")
    bundle_ffmpeg(folder)
    verify_bundle(folder)
    archive = DIST / "Viska-windows-x64"
    shutil.make_archive(str(archive), "zip", DIST, folder.name)
    print(executable)
    print(archive.with_suffix(".zip"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
