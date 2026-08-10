"""Windows global shortcut backend using ``RegisterHotKey``.

Unlike the Linux backends this does not depend on X11, portals, evdev or a
keyboard hook.  Windows delivers ``WM_HOTKEY`` to a private message queue on
the listener thread, so ordinary modifier use is never observed or handled by
Viska.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from contextlib import suppress
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QObject

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend

_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_PM_NOREMOVE = 0x0000
_HOTKEY_ID = 0x5649
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000
_MODIFIER_MASK = _MOD_ALT | _MOD_CONTROL | _MOD_SHIFT | _MOD_WIN
_MODIFIERS = {
    "alt": _MOD_ALT,
    "ctrl": _MOD_CONTROL,
    "control": _MOD_CONTROL,
    "shift": _MOD_SHIFT,
    "win": _MOD_WIN,
    "super": _MOD_WIN,
}
_KEYS = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B}


def parse_windows_combo(combo: str) -> tuple[int, int] | None:
    """Parse one conventional RegisterHotKey chord, for example Ctrl+Alt+D."""
    modifiers = 0
    keys: list[str] = []
    for part in (piece.strip().lower() for piece in combo.split("+")):
        if not part:
            continue
        modifier = _MODIFIERS.get(part)
        if modifier is not None:
            modifiers |= modifier
        else:
            keys.append(part)
    if len(keys) != 1 or not modifiers:
        return None
    key = keys[0]
    if len(key) == 1 and key.isascii() and (key.isalpha() or key.isdigit()):
        return modifiers, ord(key.upper())
    virtual_key = _KEYS.get(key)
    return (modifiers, virtual_key) if virtual_key is not None else None


def hotkey_message_matches(lparam: int, modifiers: int, virtual_key: int) -> bool:
    """Reject a WM_HOTKEY that includes an unconfigured modifier.

    ``RegisterHotKey`` normally performs this match itself; checking the
    packed message too makes the safety property explicit and testable.
    """
    received_modifiers = lparam & 0xFFFF
    received_key = (lparam >> 16) & 0xFFFF
    return received_key == virtual_key and (received_modifiers & _MODIFIER_MASK) == modifiers


class WindowsHotkeyBackend(HotkeyBackend):
    """A native Ctrl+Alt+D toggle listener. PTT is intentionally unsupported."""

    id = "windows"
    name = "Windows (RegisterHotKey)"
    capabilities = Capability.TOGGLE

    def __init__(self, combo: str = "ctrl+alt+d", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._combo = combo
        self._parsed = parse_windows_combo(combo)
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._started = False
        self._start_error = ""

    def probe(self) -> BackendStatus:
        if sys.platform != "win32":
            status = BackendStatus("unavailable", "Windows-only backend")
        elif self._parsed is None:
            status = BackendStatus(
                "unavailable",
                f"unsupported global shortcut: {self._combo}",
                "Use modifiers plus one key, for example Ctrl+Alt+D.",
            )
        else:
            status = BackendStatus("ready", f"native global shortcut {self._combo}")
        self._set_status(status)
        return status

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self._started
        if not self.probe().usable or self._parsed is None:
            return False
        self._ready.clear()
        self._stopped.clear()
        self._started = False
        self._start_error = ""
        self._thread = threading.Thread(target=self._message_loop, name="viska-hotkey", daemon=True)
        self._thread.start()
        if not self._ready.wait(2.0) or not self._started:
            detail = self._start_error or "Windows hotkey thread did not start"
            self._set_status(BackendStatus("unavailable", detail, self._conflict_hint()))
            self.stop()
            return False
        self._set_status(BackendStatus("ready", f"active: {self._combo}"))
        return True

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        if self._thread_id:
            with suppress(Exception):
                self._user32().PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
        self._stopped.wait(1.0)
        thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = 0
        self._started = False

    def _message_loop(self) -> None:
        user32: Any = None
        registered = False
        try:
            user32 = self._user32()
            self._thread_id = int(self._kernel32().GetCurrentThreadId())
            # Explicitly create this thread's queue before the starter tries to stop it.
            message = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, _PM_NOREMOVE)
            modifiers, virtual_key = self._parsed or (0, 0)
            registered = bool(
                user32.RegisterHotKey(None, _HOTKEY_ID, modifiers | _MOD_NOREPEAT, virtual_key)
            )
            if not registered:
                self._start_error = f"{self._combo} is already registered by another application"
                return
            self._started = True
            self._ready.set()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if (
                    message.message == _WM_HOTKEY
                    and message.wParam == _HOTKEY_ID
                    and hotkey_message_matches(int(message.lParam), modifiers, virtual_key)
                ):
                    self.toggleRequested.emit()
        except Exception as exc:
            self._start_error = f"Windows hotkey failed: {exc}"
        finally:
            if registered and user32 is not None:
                with suppress(Exception):
                    user32.UnregisterHotKey(None, _HOTKEY_ID)
            self._ready.set()
            self._stopped.set()

    @staticmethod
    def _user32() -> Any:
        user32 = ctypes.__dict__["WinDLL"]("user32", use_last_error=True)
        _configure_user32(user32)
        return user32

    @staticmethod
    def _kernel32() -> Any:
        kernel32 = ctypes.__dict__["WinDLL"]("kernel32", use_last_error=True)
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        return kernel32

    @staticmethod
    def _conflict_hint() -> str:
        return "Choose another shortcut if another application already uses Ctrl+Alt+D."


def _configure_user32(user32: Any) -> None:
    """Declare the Win32 ABI so x64 handles and message parameters are intact."""
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int
