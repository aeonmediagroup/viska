"""App-wide logging: stderr + a rotating file in the XDG state dir.

Field lesson from the first Kubuntu install: failures with no log file
look like "nothing happens". `viska` logs to ~/.local/state/viska/viska.log
(or the platform equivalent) so bug reports have something to attach.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

import platformdirs


def log_file_path() -> Path:
    return Path(platformdirs.user_state_dir("viska")) / "viska.log"


def setup_logging(level: int = logging.INFO) -> Path | None:
    """Idempotent; returns the log file path (None if unwritable)."""
    root = logging.getLogger("viska")
    if root.handlers:
        return log_file_path()
    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"
    )
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root.addHandler(stream)
    path = log_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(file_handler)
        return path
    except OSError:
        return None
