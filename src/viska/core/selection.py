"""Read an external application's selection without replacing its contents."""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QClipboard, QGuiApplication

log = logging.getLogger("viska.selection")

_MODIFIER_MASK = 0x100000 | 0x20000 | 0x80000 | 0x40000


def _mac_modifiers_down() -> bool:
    import Quartz  # type: ignore[import-untyped]

    return bool(Quartz.CGEventSourceFlagsState(1) & _MODIFIER_MASK)


def _mac_self_focused() -> bool:
    import AppKit  # type: ignore[import-untyped]

    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return app is not None and int(app.processIdentifier()) == os.getpid()


def _mac_clipboard_count() -> int:
    import AppKit

    return int(AppKit.NSPasteboard.generalPasteboard().changeCount())


def _mac_clipboard_text() -> str:
    import AppKit

    return str(AppKit.NSPasteboard.generalPasteboard().stringForType_(
        AppKit.NSPasteboardTypeString
    ) or "")


def _mac_copy() -> None:
    import Quartz

    for pressed in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, 8, pressed)
        Quartz.CGEventSetFlags(event, 0x100000)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _windows_user32() -> Any:
    return ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]


def _windows_modifiers_down() -> bool:
    user32 = _windows_user32()
    return any(user32.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C))


def _windows_self_focused() -> bool:
    user32 = _windows_user32()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
    ]
    process = wintypes.DWORD()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process))
    return int(process.value) == os.getpid()


def _windows_clipboard_count() -> int:
    return int(_windows_user32().GetClipboardSequenceNumber())


def _windows_copy() -> None:
    from viska.core.inject.windows import WindowsPasteBackend, _Input

    events = (_Input * 4)(
        WindowsPasteBackend._key(0x11, False),
        WindowsPasteBackend._key(0x43, False),
        WindowsPasteBackend._key(0x43, True),
        WindowsPasteBackend._key(0x11, True),
    )
    user32 = _windows_user32()
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    if user32.SendInput(4, events, ctypes.sizeof(_Input)) != 4:
        raise OSError("SendInput failed")


def _linux_self_focused() -> bool:
    window = QGuiApplication.focusWindow()
    return window is not None and window.isActive()


def _wayland_selection() -> tuple[str, str]:
    if shutil.which("wl-paste") is None:
        return "", "unsupported"
    try:
        result = subprocess.run(
            ["wl-paste", "--primary", "--no-newline"], capture_output=True,
            timeout=1, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "", "unsupported"
    if result.returncode:
        return "", "unsupported"
    text = result.stdout.decode("utf-8", errors="replace")
    return text, "" if text else "empty"


class SelectionGrabber(QObject):
    """Asynchronously return a selected string; never log or expose clipboard data."""

    finished = Signal(int, str, str)  # request id, selected text, error code
    _workerDone = Signal(int, str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._next_id = 0
        self._active: set[int] = set()
        self._workerDone.connect(self._complete, Qt.ConnectionType.QueuedConnection)

    def request(self) -> int:
        self._next_id += 1
        request_id = self._next_id
        self._active.add(request_id)
        try:
            if sys.platform == "darwin":
                self._wait_for_modifiers(request_id, _mac_modifiers_down, self._begin_mac)
            elif sys.platform == "win32":
                self._wait_for_modifiers(request_id, _windows_modifiers_down, self._begin_windows)
            elif _linux_self_focused():
                QTimer.singleShot(0, lambda: self._complete(request_id, "", "self"))
            elif os.environ.get("WAYLAND_DISPLAY"):
                threading.Thread(target=self._run_wayland, args=(request_id,), daemon=True).start()
            elif os.environ.get("DISPLAY"):
                clipboard = QGuiApplication.clipboard()
                text = clipboard.text(QClipboard.Mode.Selection) if clipboard else ""
                QTimer.singleShot(0, lambda: self._complete(request_id, text,
                                                              "" if text else "empty"))
            else:
                QTimer.singleShot(0, lambda: self._complete(request_id, "", "unsupported"))
        except Exception:
            QTimer.singleShot(0, lambda: self._complete(request_id, "", "unsupported"))
        return request_id

    def _wait_for_modifiers(self, request_id: int, held: Any, begin: Any) -> None:
        deadline = time.monotonic() + 1.5

        def check() -> None:
            try:
                if held() and time.monotonic() < deadline:
                    QTimer.singleShot(30, check)
                else:
                    begin(request_id)
            except Exception:
                self._complete(request_id, "", "unsupported")

        QTimer.singleShot(0, check)

    def _begin_mac(self, request_id: int) -> None:
        self._begin_copy(request_id, _mac_self_focused, _mac_clipboard_count,
                         _mac_copy, _mac_clipboard_text)

    def _begin_windows(self, request_id: int) -> None:
        clipboard = QGuiApplication.clipboard()
        self._begin_copy(request_id, _windows_self_focused, _windows_clipboard_count,
                         _windows_copy, lambda: clipboard.text() if clipboard else "")

    def _begin_copy(self, request_id: int, self_focused: Any, count: Any,
                    copy: Any, text: Any) -> None:
        try:
            if self_focused():
                self._complete(request_id, "", "self")
                return
            before = count()
            copy()
            deadline = time.monotonic() + 0.6

            def poll() -> None:
                try:
                    if count() != before:
                        selected = text()
                        self._complete(request_id, selected, "" if selected else "empty")
                    elif time.monotonic() < deadline:
                        QTimer.singleShot(30, poll)
                    else:
                        self._complete(request_id, "", "empty")
                except Exception:
                    self._complete(request_id, "", "unsupported")

            QTimer.singleShot(30, poll)
        except Exception:
            self._complete(request_id, "", "unsupported")

    def _run_wayland(self, request_id: int) -> None:
        try:
            text, error = _wayland_selection()
        except Exception:
            text, error = "", "unsupported"
        self._workerDone.emit(request_id, text, error)

    def _complete(self, request_id: int, text: str, error: str) -> None:
        if request_id in self._active:
            self._active.remove(request_id)
            try:
                self.finished.emit(request_id, text, error)
            except Exception:
                log.warning("selection_callback_failed")
