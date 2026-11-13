"""The injection rungs: ydotool, IBus, wtype, xdotool, clipboard.

Platform notes (docs/RESEARCH.md §3):
- ydotool is the Wayland workhorse but types ASCII only — non-ASCII goes
  clipboard + synthetic Ctrl+V. Needs ydotoold running.
- wtype is dead on KWin/Mutter (no zwp_virtual_keyboard) — wlroots only.
- xdotool exits 0 while typing into the void for native Wayland windows;
  only trustworthy on real X11 sessions.
- The clipboard rung notifies only after successful publication; the router
  reports failures so the user can recover from Recent segments.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtGui import QGuiApplication

from viska.core.hotkeys.base import session_type
from viska.core.inject import modifier_guard
from viska.core.inject.base import InjectorBackend, NotifyFn
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus

log = logging.getLogger("viska.inject")

_RUN_TIMEOUT_S = 10
_CLIPBOARD_COMMIT_TIMEOUT_S = 0.40
_CLIPBOARD_STABLE_S = 0.08
_CLIPBOARD_POLL_S = 0.01
_CLIPBOARD_COMMAND_TIMEOUT_S = 0.50
_KLIPPER_CALL_TIMEOUT_MS = 500
_WL_CLIPBOARD_MIME = "text/plain;charset=utf-8"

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
    if _is_linux_wayland():
        if _publish_wayland_clipboard(text):
            return True
        _set_qt_clipboard(text)
        # A background Qt application cannot verify that it owns the Wayland
        # selection. Keep the compatibility copy, but never claim success.
        return False
    return _set_qt_clipboard(text)


def _is_linux_wayland() -> bool:
    return sys.platform.startswith("linux") and session_type() == "wayland"


def _set_qt_clipboard(text: str) -> bool:
    try:
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            return False
        clipboard.setText(text)
    except Exception:
        return False
    return True


def _run_clipboard_command(
    cmd: list[str], *, input_bytes: bytes | None = None, capture_stdout: bool = False
) -> tuple[bool, bytes]:
    """Run an optional clipboard helper without involving a shell or long pipes."""
    try:
        result = subprocess.run(
            cmd,
            input=input_bytes,
            stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
            # wl-copy forks a long-lived clipboard owner. Its child must not
            # inherit a pipe that communicate() waits to reach EOF on.
            stderr=subprocess.DEVNULL,
            timeout=_CLIPBOARD_COMMAND_TIMEOUT_S,
            check=False,
        )
    except Exception:
        return False, b""
    if result.returncode != 0:
        return False, b""
    return True, bytes(result.stdout or b"") if capture_stdout else b""


def _publish_wl_clipboard(text: str) -> bool | None:
    """Publish and read back a Wayland selection through wl-clipboard.

    Qt can immediately read back the MIME data it has just assigned locally;
    that does not prove KWin/Klipper has made the selection available to a
    second client.  When the paired ``wl-copy``/``wl-paste`` tools are already
    installed, use them as an external compositor round-trip.  ``None`` means
    the optional helper is absent, while ``False`` is a real publish or
    read-back failure.
    """
    wl_copy = shutil.which("wl-copy")
    wl_paste = shutil.which("wl-paste")
    if wl_copy is None or wl_paste is None:
        return None
    encoded = text.encode("utf-8")
    # wl-copy forks a background selection owner by default.  Deliberately do
    # not pass --foreground: subprocess.run then returns after publication
    # while the helper keeps serving the compositor-owned clipboard data.
    copied, _ = _run_clipboard_command(
        [wl_copy, "--type", _WL_CLIPBOARD_MIME], input_bytes=encoded, capture_stdout=False
    )
    if not copied:
        return False
    pasted, received = _run_clipboard_command(
        [wl_paste, "--no-newline", "--type", _WL_CLIPBOARD_MIME], capture_stdout=True
    )
    return pasted and received == encoded


def _klipper_dbus() -> tuple[Any, Any, Any] | None:
    """Return the Klipper session bus and message class without autostarting it."""
    if not _is_linux_wayland():
        return None
    try:
        from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return None
        return bus, QDBusMessage, QDBus.CallMode.Block
    except Exception:
        return None


def _publish_klipper_clipboard(text: str) -> bool | None:
    """Ask an existing Klipper instance to own text, then read it back.

    Klipper's readback is history-top verification, not an end-to-end
    compositor proof. It is nevertheless an external owner and avoids a
    background Qt process pretending that its local MIME object is global.
    """
    if not _is_linux_wayland():
        return None
    dbus = _klipper_dbus()
    if dbus is None:
        return None
    bus, message_class, block_mode = dbus
    try:
        def call(method: str, arguments: list[str]) -> Any:
            message = message_class.createMethodCall(
                "org.kde.klipper", "/klipper", "org.kde.klipper.klipper", method
            )
            message.setAutoStartService(False)
            message.setArguments(arguments)
            return bus.call(message, block_mode, _KLIPPER_CALL_TIMEOUT_MS)

        set_reply = call("setClipboardContents", [text])
        if set_reply.type() == message_class.MessageType.ErrorMessage:
            return False
        read_reply = call("getClipboardContents", [])
        if read_reply.type() == message_class.MessageType.ErrorMessage:
            return False
        arguments = read_reply.arguments()
        return len(arguments) == 1 and arguments[0] == text
    except Exception:
        return False


def _publish_wayland_clipboard(text: str) -> bool:
    """Publish through an external owner, preferring KDE's Klipper service."""
    klipper = _publish_klipper_clipboard(text)
    if klipper is True:
        log.info("Wayland clipboard backend=klipper status=verified")
        return True
    log.info(
        "Wayland clipboard backend=klipper status=%s",
        "missing" if klipper is None else "failed",
    )
    wl_clipboard = _publish_wl_clipboard(text)
    if wl_clipboard is True:
        log.info("Wayland clipboard backend=wl-clipboard status=verified")
        return True
    log.info(
        "Wayland clipboard backend=wl-clipboard status=%s",
        "missing" if wl_clipboard is None else "failed",
    )
    return False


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
    """Publish *text* and verify it before any synthetic paste command.

    Wayland uses Klipper or wl-clipboard as an external owner. Never enqueue a
    Qt ownership change on failure: it could race the router's next attempt.
    The Qt stable-text check is retained only for other display systems.
    """
    if _is_linux_wayland():
        return _publish_wayland_clipboard(text)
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
        if shutil.which("ydotoold") is None:
            return BackendStatus("unavailable", "this ydotool version is too old (no ydotoold)")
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
        return self.inject_prepared(text)

    def inject_prepared(self, text: str) -> bool:
        """Paste a clipboard selection already verified by the delivery router."""
        del text
        # A still-held Ctrl/Alt/Super would turn the paste into another chord.
        modifier_guard.wait_for_modifiers_released()
        chord = [
            f"{_KEY_LEFTCTRL}:1", f"{_KEY_V}:1", f"{_KEY_V}:0", f"{_KEY_LEFTCTRL}:0"
        ]
        return _run(["ydotool", "key", *chord])

    def press_enter(self) -> bool:
        modifier_guard.wait_for_modifiers_released()
        return _run(["ydotool", "key", "28:1", "28:0"])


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
        # Typed "\n" is a Return key press, which sends chat messages. Multi-line
        # text goes through the clipboard instead.
        if "\n" in text and not prepare_clipboard_for_paste(text):
            return False
        return self.inject_prepared(text)

    def inject_prepared(self, text: str) -> bool:
        modifier_guard.wait_for_modifiers_released()
        if "\n" in text:
            return _run(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"])
        return _run(["wtype", "--", text])

    def press_enter(self) -> bool:
        modifier_guard.wait_for_modifiers_released()
        return _run(["wtype", "-k", "Return"])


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
        # Typed "\n" is a Return key press, which sends chat messages. Multi-line
        # text goes through the clipboard instead.
        if "\n" in text and not prepare_clipboard_for_paste(text):
            return False
        return self.inject_prepared(text)

    def inject_prepared(self, text: str) -> bool:
        modifier_guard.wait_for_modifiers_released()
        if "\n" in text:
            return _run(["xdotool", "key", "--clearmodifiers", "ctrl+v"])
        return _run(["xdotool", "type", "--clearmodifiers", "--", text])

    def press_enter(self) -> bool:
        modifier_guard.wait_for_modifiers_released()
        return _run(["xdotool", "key", "--clearmodifiers", "Return"])


class ClipboardBackend(InjectorBackend):
    """The bottom rung: publish text and notify only on success."""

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
        if sys.platform.startswith("linux") and session_type() == "wayland":
            if shutil.which("wl-copy") is not None and shutil.which("wl-paste") is not None:
                return BackendStatus("ready", "verified through wl-clipboard")
            return BackendStatus(
                "degraded",
                "Qt clipboard fallback cannot be read back by another Wayland client",
                "Install the recommended wl-clipboard package for verified clipboard delivery.",
            )
        return BackendStatus("ready", "fallback — text is copied, you paste")

    def inject(self, text: str) -> bool:
        copy = prepare_clipboard_for_paste(text) if _is_linux_wayland() else set_clipboard(text)
        if not copy:
            return False
        return self.inject_prepared(text)

    def inject_prepared(self, text: str) -> bool:
        """Notify after a caller has already published the clipboard text."""
        del text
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


def default_ladder_backends(
    notify: NotifyFn | None = None, *, settings: SettingsService | None = None
) -> list[InjectorBackend]:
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
        ladder = [YdotoolBackend()]
        if sys.platform.startswith("linux") and session_type() == "wayland":
            from viska.core.inject.portal import PortalRemoteDesktopBackend

            ladder.append(PortalRemoteDesktopBackend(settings))
        ladder.extend([IBusBackend(), WtypeBackend(), XdotoolBackend()])
    ladder.append(ClipboardBackend(notify))
    return ladder
