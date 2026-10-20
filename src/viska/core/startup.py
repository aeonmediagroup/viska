"""Runtime bootstrap helpers that are safe to import before Qt."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from collections import deque
from io import TextIOWrapper
from pathlib import Path
from typing import Any

_STDIO_FALLBACKS: list[TextIOWrapper] = []
_logging_initialized = False
_log_path: Path | None = None
_MAX_STARTUP_STACK_FRAMES = 5
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SAFE_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


def configure_windowed_stdio() -> None:
    """Give console-less processes writable streams required by native wrappers."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is not None:
            continue
        # Intentionally process-lifetime: native wrappers may flush it much later.
        stream = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
        setattr(sys, name, stream)
        _STDIO_FALLBACKS.append(stream)


def initialize_logging(path: Path | None = None) -> Path | None:
    """Configure the application log before importing Qt or the app shell."""
    configure_windowed_stdio()
    from viska import __version__
    from viska.core.log import setup_logging

    global _logging_initialized, _log_path
    if _logging_initialized:
        return _log_path
    configured = setup_logging() if path is None else setup_logging(path=path)
    logging.getLogger("viska").info("Viska %s starting (log: %s)", __version__, configured)
    _log_path = configured
    _logging_initialized = True
    return configured


def _safe_exception_class_name(exc: BaseException) -> str:
    """Return an exception class name only when it is safe to log."""
    name = type(exc).__name__
    return name if _SAFE_IDENTIFIER.fullmatch(name) else "unknown"


def _limited_stack_frames(exc: BaseException) -> list[dict[str, str | int]]:
    """Describe a bounded traceback without paths, source, or frame locals."""
    frames: deque[dict[str, str | int]] = deque(maxlen=_MAX_STARTUP_STACK_FRAMES)
    traceback = exc.__traceback__
    while traceback is not None:
        code = traceback.tb_frame.f_code
        filename = code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
        frames.append({"file": filename, "line": traceback.tb_lineno, "function": code.co_name})
        traceback = traceback.tb_next
    return list(frames)


def _numeric_import_error_detail(exc: ImportError, attribute: str) -> int | None:
    """Return numeric OS details from an import failure without its message."""
    for candidate in (exc, exc.__cause__, exc.__context__):
        if candidate is None:
            continue
        value = getattr(candidate, attribute, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def log_startup_failure(exc: BaseException) -> None:
    """Log a structured, privacy-safe summary of a launcher failure."""
    diagnostic: dict[str, object] = {
        "exception": _safe_exception_class_name(exc),
        "frames": _limited_stack_frames(exc),
    }
    if isinstance(exc, ImportError):
        module_name = exc.name
        if isinstance(module_name, str) and _SAFE_MODULE_NAME.fullmatch(module_name):
            diagnostic["module"] = module_name
        for attribute in ("errno", "winerror"):
            value = _numeric_import_error_detail(exc, attribute)
            if value is not None:
                diagnostic[attribute] = value
    logging.getLogger("viska").error(
        "startup_failed diagnostic=%s",
        json.dumps(diagnostic, separators=(",", ":"), sort_keys=True),
    )


def smoke_log_path(argv: list[str]) -> Path | None:
    """Derive an isolated smoke log from the explicit report destination."""
    if "--smoke-test" not in argv:
        return None
    for index, argument in enumerate(argv):
        if argument == "--report" and index + 1 < len(argv):
            return Path(argv[index + 1]).with_suffix(".log")
        if argument.startswith("--report="):
            return Path(argument.partition("=")[2]).with_suffix(".log")
    return None


def no_console_subprocess_kwargs() -> dict[str, Any]:
    """Return subprocess options that suppress helper consoles on Windows."""
    if sys.platform != "win32":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}


def show_startup_error(log_path: Path | None) -> None:
    """Surface a fixed, privacy-safe fatal message in windowed builds."""
    message = (
        f"Viska could not start. Details were written to:\n{log_path}"
        if log_path is not None
        else "Viska could not start, and no diagnostic log could be created."
    )
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Viska", 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)
