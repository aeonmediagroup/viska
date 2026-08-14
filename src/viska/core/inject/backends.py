"""The injection rungs: ydotool, IBus, wtype, xdotool, clipboard.

Platform notes (docs/RESEARCH.md §3):
- ydotool is the Wayland workhorse but types ASCII only — non-ASCII goes
  clipboard + synthetic Ctrl+V. Needs ydotoold running.
- wtype is dead on KWin/Mutter (no zwp_virtual_keyboard) — wlroots only.
- xdotool exits 0 while typing into the void for native Wayland windows;
  only trustworthy on real X11 sessions.
- The clipboard rung always works and always notifies (text is never
  lost silently — CLAUDE.md rule).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtGui import QGuiApplication

from viska.core.hotkeys.base import session_type
from viska.core.inject.base import InjectorBackend, NotifyFn
from viska.core.status import BackendStatus

_RUN_TIMEOUT_S = 10
_CLIPBOARD_COMMIT_TIMEOUT_S = 0.40
_CLIPBOARD_STABLE_S = 0.08
_CLIPBOARD_POLL_S = 0.01

# Linux input-event codes for the synthetic paste chord.
_KEY_LEFTCTRL = 29
_KEY_V = 47


def _run(cmd: list[str]) -> bool:
    try:
        return (
            subprocess.run(cmd, capture_output=True, timeout=_RUN_TIMEOUT_S, check=False)
            .returncode
            == 0
        )
    except Exception:
        return False


def set_clipboard(text: str) -> bool:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return False
    clipboard.setText(text)
    return True


def _process_clipboard_events() -> None:
    """Let Qt send pending clipboard ownership changes to the compositor."""
    QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)


def _wait_for_clipboard_commit(
    clipboard: object,
    text: str,
    *,
    timeout_s: float = _CLIPBOARD_COMMIT_TIMEOUT_S,
    stable_s: float = _CLIPBOARD_STABLE_S,
    poll_s: float = _CLIPBOARD_POLL_S,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    process_events: Callable[[], None] = _process_clipboard_events,
) -> bool:
    """Wait until the new selection survives a compositor event round-trip.

    On Wayland, ``QClipboard.setText()`` updates Qt's local MIME object before
    KWin has necessarily installed it as the compositor selection.  Sending a
    synthetic Ctrl+V in that window can make the target request the previous
    selection.  Requiring a short stable interval after pumping events closes
    that race.  The injectable timing functions keep this deterministic in
    regression tests.
    """
    deadline = clock() + timeout_s
    stable_since: float | None = None
    while True:
        process_events()
        now = clock()
        try:
            matches = clipboard.text() == text  # type: ignore[attr-defined]
        except Exception:
            return False
        if matches:
            if stable_since is None:
                stable_since = now
            elif now - stable_since >= stable_s:
                return True
        else:
            stable_since = None
        if now >= deadline:
            return False
        sleep(poll_s)


def prepare_clipboard_for_paste(text: str) -> bool:
    """Publish *text* and verify it before any synthetic paste command."""
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return False
    clipboard.setText(text)
    return _wait_for_clipboard_commit(clipboard, text)


class YdotoolBackend(InjectorBackend):
    id = "ydotool"
    name = "ydotool"

    def socket_path(self) -> Path:
        env = os.environ.get("YDOTOOL_SOCKET")
        if env:
            return Path(env)
        # `os.getuid` is absent from Windows' runtime and type surface. This
        # backend is Linux-only, but keeping the lookup lazy lets the shared
        # module still type-check and package natively on Windows.
        uid = int(getattr(os, "getuid", lambda: 0)())
        return Path(f"/run/user/{uid}/.ydotool_socket")

    def probe(self) -> BackendStatus:
        if shutil.which("ydotool") is None:
            return BackendStatus(
                "unavailable", "ydotool is not installed", "Install the ydotool package."
            )
        if not self.socket_path().exists():
            return BackendStatus(
                "unavailable",
                "ydotoold is not running",
                "Enable it: systemctl --user enable --now ydotool.service "
                "(or start ydotoold manually).",
            )
        return BackendStatus("ready", "ydotoold socket present")

    def inject(self, text: str) -> bool:
        # Always clipboard + synthetic Ctrl+V. `ydotool type` emits raw
        # keycodes that assume a US layout — on a Swedish layout "I'm"
        # became "Iäm" and "?" became "_" (field bug). Pasting is the only
        # layout-independent path. No clipboard restore: there is no
        # race-free way on Wayland.
        if not prepare_clipboard_for_paste(text):
            return False
        chord = [
            f"{_KEY_LEFTCTRL}:1", f"{_KEY_V}:1", f"{_KEY_V}:0", f"{_KEY_LEFTCTRL}:0"
        ]
        return _run(["ydotool", "key", *chord])


class IBusBackend(InjectorBackend):
    """Unicode-correct path on KDE Wayland via an IBus commit_text engine.

    The engine itself (an IBus component the user selects as input
    method) is built and verified on the Kubuntu VM — until then this
    rung reports itself unavailable with an honest explanation.
    """

    id = "ibus"
    name = "IBus commit_text"

    def probe(self) -> BackendStatus:
        if shutil.which("ibus") is None:
            return BackendStatus(
                "unavailable", "IBus is not installed", "Install the ibus package."
            )
        return BackendStatus(
            "unavailable",
            "Viska's IBus engine is not implemented yet (arrives with the VM bring-up)",
            'KDE: System Settings → Virtual Keyboard → "IBus Wayland" once available.',
        )

    def inject(self, text: str) -> bool:
        return False


class WtypeBackend(InjectorBackend):
    id = "wtype"
    name = "wtype"

    def probe(self) -> BackendStatus:
        if session_type() != "wayland":
            return BackendStatus("unavailable", "not a Wayland session")
        desktop = " ".join(
            os.environ.get(name, "")
            for name in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
        ).lower()
        if "kde" in desktop or "plasma" in desktop:
            # KWin does not implement the virtual-keyboard protocol that
            # wtype needs.  Treating its exit code as delivery success made
            # the ladder stop before its clipboard fallback on KDE Plasma.
            return BackendStatus(
                "unavailable",
                "KWin does not support wtype virtual-keyboard injection",
                "Use ydotoold for automatic paste, or paste from the clipboard.",
            )
        if shutil.which("wtype") is None:
            return BackendStatus(
                "unavailable", "wtype is not installed", "Install the wtype package."
            )
        return BackendStatus(
            "degraded", "works on wlroots compositors only (not KWin/Mutter)"
        )

    def inject(self, text: str) -> bool:
        return _run(["wtype", "--", text])


class XdotoolBackend(InjectorBackend):
    id = "xdotool"
    name = "xdotool"

    def probe(self) -> BackendStatus:
        if session_type() == "wayland":
            # xdotool lies on XWayland (exit 0 into the void) — X11 only.
            return BackendStatus("unavailable", "Wayland session (xdotool is X11-only)")
        if not os.environ.get("DISPLAY"):
            return BackendStatus("unavailable", "no X11 display")
        if shutil.which("xdotool") is None:
            return BackendStatus(
                "unavailable", "xdotool is not installed", "Install the xdotool package."
            )
        return BackendStatus("ready", "X11 session")

    def inject(self, text: str) -> bool:
        return _run(["xdotool", "type", "--clearmodifiers", "--", text])


class ClipboardBackend(InjectorBackend):
    """The bottom rung: always usable, always tells the user."""

    id = "clipboard"
    name = "Clipboard"

    def __init__(self, notify: NotifyFn | None = None) -> None:
        super().__init__()
        self.notify = notify

    def probe(self) -> BackendStatus:
        if sys.platform == "darwin":
            return BackendStatus(
                "ready",
                "macOS default — transcript is copied for Command+V",
            )
        return BackendStatus("ready", "fallback — text is copied, you paste")

    def inject(self, text: str) -> bool:
        if not set_clipboard(text):
            return False
        if self.notify is not None:
            self.notify(
                self._tr_title(),
                self._tr_body(),
            )
        return True

    # Plain functions (not QObject): route through QCoreApplication.translate.
    @staticmethod
    def _tr_title() -> str:
        from PySide6.QtCore import QCoreApplication

        return QCoreApplication.translate("Inject", "Text copied to clipboard")

    @staticmethod
    def _tr_body() -> str:
        from PySide6.QtCore import QCoreApplication

        if sys.platform == "darwin":
            return QCoreApplication.translate("Inject", "Paste with Command+V.")
        return QCoreApplication.translate(
            "Inject", "Paste with Ctrl+V (Ctrl+Shift+V in terminals)."
        )


def default_ladder_backends(notify: NotifyFn | None = None) -> list[InjectorBackend]:
    """Platform-matrix order; the clipboard rung is always last."""
    if sys.platform == "darwin":
        from viska.core.inject.macos import MacOSPasteBackend

        return [MacOSPasteBackend(), ClipboardBackend(notify)]
    if sys.platform == "win32":
        from viska.core.inject.windows import WindowsPasteBackend

        return [WindowsPasteBackend(), ClipboardBackend(notify)]
    if session_type() == "x11":
        ladder: list[InjectorBackend] = [XdotoolBackend()]
    else:
        ladder = [YdotoolBackend(), IBusBackend(), WtypeBackend(), XdotoolBackend()]
    ladder.append(ClipboardBackend(notify))
    return ladder
