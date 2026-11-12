"""Linux-only, content-free Waybar state file."""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path


def status_path() -> Path | None:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if sys.platform != "linux" or not runtime:
        return None
    return Path(runtime) / "viska" / "status.json"


def write_status(state: str, language: str) -> None:
    path = status_path()
    if path is None:
        return
    payload = {"text": "", "alt": state, "class": state,
               "tooltip": f"Viska: {state} ({language})"}
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass


def remove_status() -> None:
    path = status_path()
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
