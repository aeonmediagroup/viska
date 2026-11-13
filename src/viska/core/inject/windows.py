"""Windows foreground-window-safe Ctrl+V output backend."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from typing import Any

from viska.core.inject.backends import prepare_clipboard_for_paste
from viska.core.inject.base import InjectorBackend
from viska.core.status import BackendStatus

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_V = 0x56
_VK_RETURN = 0x0D
_DWORD = ctypes.c_uint32
_WORD = ctypes.c_uint16
_LONG = ctypes.c_int32
_ULONG_PTR = ctypes.c_size_t


class _KeyInput(ctypes.Structure):
    _fields_ = [
        ("wVk", _WORD),
        ("wScan", _WORD),
        ("dwFlags", _DWORD),
        ("time", _DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", _LONG),
        ("dy", _LONG),
        ("mouseData", _DWORD),
        ("dwFlags", _DWORD),
        ("time", _DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HardwareInput(ctypes.Structure):
    _fields_ = [("uMsg", _DWORD), ("wParamL", _WORD), ("wParamH", _WORD)]


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", _MouseInput), ("ki", _KeyInput), ("hi", _HardwareInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", _DWORD), ("union", _InputUnion)]


class WindowsPasteBackend(InjectorBackend):
    """Paste only into the exact external HWND captured when recording ends."""

    id = "windows-paste"
    name = "Windows foreground Ctrl+V"

    def __init__(self) -> None:
        super().__init__()
        self._target: tuple[int, int] | None = None

    def probe(self) -> BackendStatus:
        if sys.platform != "win32":
            return BackendStatus("unavailable", "Windows-only backend")
        try:
            self._user32()
        except Exception as exc:
            return BackendStatus("unavailable", f"Win32 input unavailable: {exc}")
        return BackendStatus("ready", "captures foreground window then sends Ctrl+V")

    def capture_target(self) -> None:
        self._target = None
        target = self._foreground_target()
        if target is None or target[1] == os.getpid():
            return
        self._target = target

    def clear_target(self) -> None:
        self._target = None

    def take_target(self) -> tuple[int, int] | None:
        """Detach the target so multiple async recordings cannot overwrite it."""
        target = self._target
        self._target = None
        return target

    def set_target(self, target: tuple[int, int] | None) -> None:
        self._target = target

    def inject(self, text: str) -> bool:
        target = self._target
        self.clear_target()
        if target is None or target[1] == os.getpid():
            return False
        # A window can be reused by the OS, and a user can change focus while
        # transcription runs. Both the HWND and its owner PID must still match.
        if self._foreground_target() != target:
            return False
        if not prepare_clipboard_for_paste(text):
            return False
        try:
            events = (_Input * 4)(
                self._key(_VK_CONTROL, False),
                self._key(_VK_V, False),
                self._key(_VK_V, True),
                self._key(_VK_CONTROL, True),
            )
            # Passing the array itself lets ctypes decay it to LP_INPUT. A
            # pointer to the array is a different type once argtypes is set.
            return self._user32().SendInput(4, events, ctypes.sizeof(_Input)) == 4
        except Exception:
            return False

    def press_enter(self) -> bool:
        try:
            events = (_Input * 2)(self._key(_VK_RETURN, False), self._key(_VK_RETURN, True))
            return self._user32().SendInput(2, events, ctypes.sizeof(_Input)) == 2
        except Exception:
            return False

    def should_demote_on_failure(self) -> bool:
        # Focus changes are expected delivery safeguards, not a broken backend.
        return False

    @staticmethod
    def _key(virtual_key: int, released: bool) -> _Input:
        return _Input(
            type=_INPUT_KEYBOARD,
            union=_InputUnion(
                ki=_KeyInput(
                    wVk=virtual_key,
                    wScan=0,
                    dwFlags=_KEYEVENTF_KEYUP if released else 0,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )

    @classmethod
    def _foreground_target(cls) -> tuple[int, int] | None:
        try:
            hwnd = int(cls._user32().GetForegroundWindow() or 0)
            if not hwnd:
                return None
            process_id = wintypes.DWORD()
            cls._user32().GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(process_id))
            return (hwnd, int(process_id.value)) if process_id.value else None
        except Exception:
            return None

    @staticmethod
    def _user32() -> Any:
        user32 = ctypes.__dict__["WinDLL"]("user32", use_last_error=True)
        _configure_user32(user32)
        return user32


def _configure_user32(user32: Any) -> None:
    """Declare Win32 signatures explicitly; ctypes otherwise truncates HWND on x64."""
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
