# -*- mode: python ; coding: utf-8 -*-
"""One-folder PyInstaller definition for the Windows x64 preview."""

from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_delvewheel_libs_directory,
    collect_dynamic_libs,
    collect_submodules,
    get_module_file_attribute,
)


ROOT = Path(SPECPATH).parents[1]
ICON = ROOT / "build" / "windows" / "viska.ico"
WHISPER_DATA, WHISPER_DELVEWHEEL_BINARIES = collect_delvewheel_libs_directory("pywhispercpp")
CT2_DATA, CT2_DELVEWHEEL_BINARIES = collect_delvewheel_libs_directory("ctranslate2")
AV_DATA, AV_DELVEWHEEL_BINARIES = collect_delvewheel_libs_directory("av")
WHISPER_EXTENSION = Path(get_module_file_attribute("_pywhispercpp"))
WHISPER_BINARIES = [
    (str(WHISPER_EXTENSION), "."),
    *[
        (str(library), ".")
        for library in WHISPER_EXTENSION.parent.glob("*.dll")
        if library.name.lower().startswith(("whisper", "ggml"))
    ],
]
# Cohere's CrispASR runtime (crispasr.exe, downloaded on demand) imports MSVCP140,
# VCRUNTIME140, VCRUNTIME140_1 and VCOMP140, which its zip does not carry. They are
# shipped app-locally in _internal/vcredist (from Visual Studio's redistributable
# folder), and the engine puts that folder first on the child's PATH. Viska's own
# copies elsewhere in _internal are left alone; VCOMP140 only exists there under a
# wheel-mangled name.
VC_REDIST_DLLS = {
    "CRT": ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"),
    "OpenMP": ("vcomp140.dll",),
}


def _vc_redist_binaries() -> list[tuple[str, str]]:
    import glob
    import os

    roots = [os.environ.get("VCToolsRedistDir", "")]
    for program_files in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        if program_files:
            roots.extend(
                sorted(glob.glob(os.path.join(program_files, "Microsoft Visual Studio", "*", "*", "VC", "Redist", "MSVC", "*")), reverse=True)
            )
    found: list[tuple[str, str]] = []
    for kind, names in VC_REDIST_DLLS.items():
        folders = [
            folder
            for root in roots
            if root
            for folder in sorted(glob.glob(os.path.join(root, "x64", f"Microsoft.VC14*.{kind}")), reverse=True)
        ]
        folder = next((f for f in folders if all(Path(f, n).is_file() for n in names)), None)
        if folder is None:
            raise SystemExit(f"Visual C++ redistributable ({kind}, x64) not found; install VS Build Tools")
        found.extend((str(Path(folder, name)), "vcredist") for name in names)
    return found


VC_REDIST_BINARIES = _vc_redist_binaries()
PYWHISPERCPP_SUBMODULES = [
    module
    for module in collect_submodules("pywhispercpp")
    if not module.startswith("pywhispercpp.examples")
]

analysis = Analysis(
    [str(ROOT / "packaging" / "windows" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=[
        *collect_dynamic_libs("sounddevice"),
        *collect_dynamic_libs("onnxruntime"),
        *collect_dynamic_libs("sherpa_onnx"),
        *collect_dynamic_libs("pywhispercpp"),
        *collect_dynamic_libs("ctranslate2"),
        *collect_dynamic_libs("av"),
        *CT2_DELVEWHEEL_BINARIES,
        *AV_DELVEWHEEL_BINARIES,
        *WHISPER_DELVEWHEEL_BINARIES,
        *WHISPER_BINARIES,
        *VC_REDIST_BINARIES,
    ],
    datas=[
        *WHISPER_DATA,
        *CT2_DATA,
        *AV_DATA,
        (str(ROOT / "src" / "viska" / "ui"), "viska/ui"),
        (str(ROOT / "src" / "viska" / "data"), "viska/data"),
        (
            str(ROOT / "src" / "viska" / "core" / "proofread" / "prompts"),
            "viska/core/proofread/prompts",
        ),
    ],
    hiddenimports=[
        *collect_submodules("keyring.backends"),
        *PYWHISPERCPP_SUBMODULES,
        *collect_submodules("faster_whisper"),
        *collect_submodules("ctranslate2"),
        *collect_submodules("av"),
        # Host mode: uvicorn selects its protocol/loop modules by name at runtime.
        *collect_submodules("uvicorn"),
        *collect_submodules("starlette"),
        "wsproto",
        "h11",
        "python_multipart",
        "segno",  # pairing QR code (host mode)
        "cryptography",  # certificate of the local-network listener (host mode)
        "_pywhispercpp",
        "onnxruntime",
        *collect_submodules("sherpa_onnx"),
        "sounddevice",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # jeepney is in the dev extra for the portal tests; it is Linux-only
        # at runtime and must not ship in the Windows app.
        "jeepney",
        "ApplicationServices",
        "AppKit",
        "Quartz",
        "evdev",
        "pynput",
        "PySide6.QtDBus",
        "PySide6.QtMultimedia",
    ],
    noarchive=False,
    optimize=0,
)

# QtWebEngine is not part of Viska and would make the preview needlessly large.
analysis.binaries = [entry for entry in analysis.binaries if "QtWebEngine" not in entry[0]]
analysis.datas = [entry for entry in analysis.datas if "QtWebEngine" not in entry[0]]

pyz = PYZ(analysis.pure)

executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="Viska",
    icon=str(ICON),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

collected = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="Viska",
)
