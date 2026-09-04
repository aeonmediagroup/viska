"""App-wide logging: stderr + a rotating file in the XDG state dir.

Field lesson from the first Kubuntu install: failures with no log file
look like "nothing happens". `viska` logs to ~/.local/state/viska/viska.log
(or the platform equivalent) so bug reports have something to attach.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

import platformdirs


class _ViskaStreamHandler(logging.StreamHandler):
    """Marks the stderr handler so repeated setup does not duplicate it."""


def log_file_path() -> Path:
    return Path(platformdirs.user_state_dir("viska")) / "viska.log"


def setup_logging(level: int = logging.INFO, path: Path | None = None) -> Path | None:
    """Idempotent; returns the log file path (None if unwritable)."""
    root = logging.getLogger("viska")
    path = path or log_file_path()
    for handler in root.handlers:
        if isinstance(handler, logging.handlers.RotatingFileHandler):
            return Path(handler.baseFilename)
    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"
    )
    if not any(isinstance(handler, _ViskaStreamHandler) for handler in root.handlers):
        stream = _ViskaStreamHandler(sys.__stderr__)
        stream.setFormatter(formatter)
        root.addHandler(stream)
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
