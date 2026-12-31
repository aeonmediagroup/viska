# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller definition for the local Viska macOS bundle."""

from pathlib import Path
import tomllib

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules


ROOT = Path(SPECPATH).parents[1]
ICON = ROOT / "packaging" / "macos" / "assets" / "viska-anslag.icns"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]["version"]

# The LGPL FFmpeg that Viska runs for imported audio and films comes from
# packaging/macos/build_ffmpeg.sh; the bundle must not silently ship without it.
FFMPEG_DIR = ROOT / "build" / "macos-ffmpeg" / "out"
FFMPEG_BINARY = FFMPEG_DIR / "ffmpeg"
FFMPEG_LICENSE = FFMPEG_DIR / "LICENSE.md"
if not (FFMPEG_BINARY.is_file() and FFMPEG_LICENSE.is_file()):
    raise SystemExit(
        "The bundled FFmpeg is missing. Run packaging/macos/build_ffmpeg.sh first "
        f"(expected {FFMPEG_BINARY} and {FFMPEG_LICENSE})."
    )

hidden_imports = [
    "ApplicationServices",
    "AppKit",
    "Quartz",
    "onnxruntime",
    *collect_submodules("sherpa_onnx"),
    *collect_submodules("keyring.backends"),
    *collect_submodules("pywhispercpp"),
    # Host mode: uvicorn selects its protocol/loop modules by name at runtime.
    *collect_submodules("uvicorn"),
    *collect_submodules("starlette"),
    "wsproto",
    "h11",
    "python_multipart",
    "segno",  # pairing QR code (host mode)
    "cryptography",  # certificate of the local-network listener (host mode)
]

analysis = Analysis(
    [str(ROOT / "packaging" / "macos" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=[*collect_dynamic_libs("sherpa_onnx"), (str(FFMPEG_BINARY), "ffmpeg")],
    datas=[
        (str(ROOT / "src" / "viska" / "ui"), "viska/ui"),
        (str(ROOT / "src" / "viska" / "data"), "viska/data"),
        (
            str(ROOT / "src" / "viska" / "core" / "proofread" / "prompts"),
            "viska/core/proofread/prompts",
        ),
        (str(FFMPEG_LICENSE), "ffmpeg"),
    ],
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # jeepney is dev-only here (portal tests); Linux-only at runtime.
    excludes=["evdev", "jeepney", "PySide6.QtMultimedia"],
    noarchive=False,
    optimize=0,
)

# PyInstaller's QtQml hook collects every installed QML module. Viska does not
# import QtWebEngine, and excluding that unused 200+ MB framework also avoids a
# macOS ad-hoc signing failure in the upstream PySide6 WebEngine framework.
analysis.binaries = [
    entry for entry in analysis.binaries if "QtWebEngine" not in entry[0]
]
analysis.datas = [
    entry for entry in analysis.datas if "QtWebEngine" not in entry[0]
]

pyz = PYZ(analysis.pure)

executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="Viska",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

collected = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="Viska",
)

app = BUNDLE(
    collected,
    name="Viska.app",
    icon=str(ICON),
    bundle_identifier="se.idealvision.viska",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": "Viska",
        "CFBundleName": "Viska",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "14.0",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": (
            "Viska records microphone audio only when you start dictation."
        ),
        # macOS asks once before an app talks to devices on the local network (host mode
        # with "reachable on the local network", and a Remote GPU on the same network).
        "NSLocalNetworkUsageDescription": (
            "Viska connects to your own Viska host on the local network."
        ),
    },
)
