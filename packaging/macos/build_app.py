"""Build the local, unsigned Viska.app used for macOS testing."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = Path(__file__).with_name("viska.spec")
DIST = ROOT / "dist" / "macos"
WORK = ROOT / "build" / "macos"


def main() -> int:
    if sys.platform != "darwin":
        raise SystemExit("The macOS app bundle must be built on macOS.")
    try:
        import PyInstaller.__main__
    except ImportError as exc:
        raise SystemExit(
            "Install the local build dependency: "
            'uv pip install --python .venv/bin/python "pyinstaller>=6.14"'
        ) from exc

    from viska.core.i18n import I18N_DIR, compile_translations

    # The frozen app does not ship Qt's developer tools. Compile every bundled
    # translation (.ts -> .qm) before PyInstaller snapshots viska/data.
    if not compile_translations(I18N_DIR):
        raise SystemExit("Could not compile the bundled translations with pyside6-lrelease.")

    shutil.rmtree(WORK, ignore_errors=True)
    PyInstaller.__main__.run(
        [
            str(SPEC),
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST),
            "--workpath",
            str(WORK),
        ]
    )
    bundle = DIST / "Viska.app"
    if not bundle.is_dir():
        raise SystemExit(f"Build completed without the expected bundle: {bundle}")
    print(bundle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
