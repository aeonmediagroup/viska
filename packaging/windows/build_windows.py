"""Build the unsigned one-folder Windows x64 preview and its zip archive."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = Path(__file__).with_name("viska.spec")
DIST = ROOT / "dist" / "windows"
WORK = ROOT / "build" / "windows"
PYINSTALLER_WORK = WORK / "pyinstaller"
SOURCE_ICON = ROOT / "packaging" / "icons" / "se.idealvision.viska.png"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def write_windows_icon(destination: Path) -> None:
    """Generate a real multi-resolution ICO from the shared source artwork."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit('Install the Windows build extra: pip install "viska[windows]"') from exc
    with Image.open(SOURCE_ICON) as source:
        sizes = [(size, size) for size in ICON_SIZES]
        source.convert("RGBA").save(destination, format="ICO", sizes=sizes)


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("The Windows preview must be built on Windows.")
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
    archive = DIST / "Viska-windows-x64"
    shutil.make_archive(str(archive), "zip", DIST, folder.name)
    print(executable)
    print(archive.with_suffix(".zip"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
