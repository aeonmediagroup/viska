"""Print missing Windows DLL dependencies before the PyAV import smoke test."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
from pathlib import Path

import pefile


def main() -> None:
    spec = importlib.util.find_spec("av")
    if spec is None or spec.origin is None:
        print("PyAV package not installed", flush=True)
        return
    package = Path(spec.origin).resolve().parent
    libraries = package.parent / "av.libs"
    core = next(iter(package.glob("_core*.pyd")), None)
    if core is None:
        print("PyAV _core extension not installed", flush=True)
        return

    bundled = {path.name.lower() for path in libraries.glob("*.dll")}
    candidates = [core, *libraries.glob("*.dll")]
    system = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
    python = Path(sys.base_prefix)
    missing: set[str] = set()
    for candidate in candidates:
        image = pefile.PE(str(candidate), fast_load=False)
        for entry in getattr(image, "DIRECTORY_ENTRY_IMPORT", ()):
            name = entry.dll.decode("ascii", errors="replace")
            lower = name.lower()
            if lower.startswith(("api-ms-win-", "ext-ms-win-")):
                continue
            if (
                lower not in bundled
                and not (system / name).exists()
                and not (python / name).exists()
            ):
                missing.add(name)
        image.close()
    print(
        f"PyAV dependency inventory: {len(bundled)} bundled DLLs; "
        f"missing direct imports: {', '.join(sorted(missing)) or 'none'}",
        flush=True,
    )

    add_directory = getattr(os, "add_dll_directory", None)
    handle = add_directory(str(libraries)) if libraries.is_dir() and add_directory else None
    try:
        for candidate in candidates:
            try:
                ctypes.WinDLL(str(candidate))
            except OSError as exc:
                print(f"PyAV DLL load failure: {candidate.name}: {exc}", flush=True)
    finally:
        if handle is not None:
            handle.close()


if __name__ == "__main__":
    main()
