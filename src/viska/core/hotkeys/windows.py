"""Windows global shortcut backend using ``RegisterHotKey``, plus an opt-in
low-level keyboard hook for the double-tap/alt/language gestures.

Unlike the Linux backends this does not depend on X11, portals or evdev.
Windows delivers ``WM_HOTKEY`` to a private message queue on the listener
thread, so ordinary modifier use is never observed by the combo path.

The double-tap gestures need to see every keystroke, which is the same
keylogging-equivalent capability the Linux evdev backend needs — so it is
opt-in behind ``windows_double_tap_enabled`` (CLAUDE.md rule; the consent
screen itself is UI work done elsewhere). When it is off, or the hook fails
to install, the three combos keep working on their own.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QObject

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend
from viska.core.hotkeys.evdev import ModifierGestures

_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_PM_NOREMOVE = 0x0000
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
_KEYS = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    # VK_F1 (0x70) … VK_F24 (0x87)
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}

# One RegisterHotKey id per action; a single wrong/conflicting combo must not
# stop the other two from registering.
_HOTKEY_ACTIONS = ("toggle", "alt", "language", "translate", "command")
_HOTKEY_IDS = {"toggle": 0x5649, "alt": 0x564A, "language": 0x564B,
               "translate": 0x564C, "command": 0x564D}

# -- low-level keyboard hook constants (Windows-only at runtime; the ctypes
# structures below are plain memory layouts and import fine everywhere so
# this module stays importable, and unit-testable, on macOS) --------------
_WH_KEYBOARD_LL = 13
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_LLKHF_INJECTED = 0x10
_ALTGR_FAKE_LCONTROL_SCANCODE = 0x21D  # bit 0x200 marks Windows' synthesized LCtrl before RAlt
_VK_LCONTROL = 0xA2
_VK_RCONTROL = 0xA3
_VK_LSHIFT = 0xA0
_VK_RSHIFT = 0xA1
_VK_SHIFT = 0x10
_VK_RMENU = 0xA5


def _is_function_key(key: str) -> bool:
    return len(key) > 1 and key[0] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24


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
    if len(keys) != 1:
        return None
    key = keys[0]
    # A lone function key is a valid global hotkey; anything else needs a
    # modifier so plain typing is never swallowed.
    if not modifiers and not _is_function_key(key):
        return None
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


def _normalize_windows_key(vk: int, flags: int, scan_code: int) -> str | None:
    """Pure translator: raw low-level-hook fields → ModifierGestures's keys.

    Ignores injected events outright — Viska's own Ctrl+V paste injection
    must never count as a keystroke here — and treats AltGr's synthesized
    fake left-Ctrl as a foreign key rather than a real left-Ctrl tap.
    """
    if flags & _LLKHF_INJECTED:
        return None
    if scan_code == _ALTGR_FAKE_LCONTROL_SCANCODE:
        return "altgr"
    if vk == _VK_LCONTROL:
        return "left"
    if vk == _VK_RCONTROL:
        return "right"
    if vk in (_VK_LSHIFT, _VK_RSHIFT, _VK_SHIFT):
        return "shift"
    if vk == _VK_RMENU:
        return "altgr"
    return f"vk{vk}"


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _LowLevelKeyboardHook:
    """WH_KEYBOARD_LL on its own thread with its own message loop.

    The Win32 callback only extracts (vkCode, pressed, flags, scanCode,
    time) and forwards them to ``on_event`` — no translation, no state, and
    it never logs keys or text. It always returns CallNextHookEx()
    immediately, never blocking the system's keyboard input path.
    """

    def __init__(self, on_event: Callable[[int, bool, int, int, int], None]) -> None:
        self._on_event = on_event
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook_handle = 0
        self._user32: Any = None
        self._proc: Any = None  # keeps the WINFUNCTYPE callback instance alive
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._installed = False
        self._error = ""

    @property
    def error(self) -> str:
        return self._error

    def start(self) -> bool:
        self._ready.clear()
        self._stopped.clear()
        self._installed = False
        self._error = ""
        self._thread = threading.Thread(target=self._run, name="viska-kbdhook", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self._installed

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        if self._thread_id:
            with suppress(Exception):
                _user32().PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
        self._stopped.wait(1.0)
        thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = 0

    def _callback(self, code: int, wparam: int, lparam: int) -> int:
        try:
            if code >= 0 and wparam in (_WM_KEYDOWN, _WM_KEYUP, _WM_SYSKEYDOWN, _WM_SYSKEYUP):
                info = ctypes.cast(lparam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                pressed = wparam in (_WM_KEYDOWN, _WM_SYSKEYDOWN)
                self._on_event(info.vkCode, pressed, info.flags, info.scanCode, info.time)
        except Exception:
            pass  # the hook callback must never raise into the OS
        return self._user32.CallNextHookEx(None, code, wparam, lparam)

    def _run(self) -> None:
        hook_handle = 0
        try:
            user32 = _user32()
            kernel32 = _kernel32()
            self._user32 = user32
            self._thread_id = int(kernel32.GetCurrentThreadId())
            message = wintypes.MSG()
            # Explicitly create this thread's queue before stop() can post to it.
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, _PM_NOREMOVE)
            proc_type = ctypes.__dict__["WINFUNCTYPE"](
                ctypes.c_long, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
            )
            self._proc = proc_type(self._callback)
            hmod = kernel32.GetModuleHandleW(None)
            hook_handle = user32.SetWindowsHookExW(_WH_KEYBOARD_LL, self._proc, hmod, 0)
            if not hook_handle:
                last_error = ctypes.__dict__["get_last_error"]()
                self._error = f"SetWindowsHookExW failed (error {last_error})"
                return
            self._hook_handle = hook_handle
            self._installed = True
            self._ready.set()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                pass
        except Exception as exc:
            self._error = f"keyboard hook failed: {exc}"
        finally:
            if hook_handle and self._user32 is not None:
                with suppress(Exception):
                    self._user32.UnhookWindowsHookEx(hook_handle)
            self._hook_handle = 0
            self._ready.set()
            self._stopped.set()


class WindowsHotkeyBackend(HotkeyBackend):
    """Three native RegisterHotKey combos, plus an opt-in double-tap hook."""

    id = "windows"
    name = "Windows (RegisterHotKey)"
    capabilities = Capability.TOGGLE

    def __init__(
        self,
        toggle_combo: str = "ctrl+alt+d",
        alt_combo: str = "ctrl+alt+shift+d",
        language_combo: str = "ctrl+alt+shift+l",
        translate_combo: str = "",
        command_combo: str = "",
        double_tap_enabled: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._combos = {"toggle": toggle_combo, "alt": alt_combo,
                        "language": language_combo, "translate": translate_combo,
                        "command": command_combo}
        self._parsed = {action: parse_windows_combo(c) for action, c in self._combos.items()}
        self._double_tap_enabled = double_tap_enabled
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._started = False
        self._start_error = ""
        self._failed_combos: list[str] = []
        self._hook: _LowLevelKeyboardHook | None = None
        self._gestures = ModifierGestures()
        self._keys_down: set[int] = set()

    def probe(self) -> BackendStatus:
        if sys.platform != "win32":
            status = BackendStatus("unavailable", "Windows-only backend")
        else:
            invalid = [
                f"{action}={self._combos[action]}"
                for action in _HOTKEY_ACTIONS
                if self._parsed[action] is None
                and (action not in ("translate", "command") or self._combos[action])
            ]
            if invalid:
                status = BackendStatus(
                    "unavailable",
                    f"unsupported global shortcut(s): {', '.join(invalid)}",
                    "Use modifiers plus one key, for example Ctrl+Alt+D.",
                )
            else:
                status = BackendStatus("ready", self._combo_summary())
        self._set_status(status)
        return status

    def _combo_summary(self) -> str:
        return "native global shortcuts: " + ", ".join(
            f"{action}={combo}" for action, combo in self._combos.items() if combo
        )

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self._started
        if not self.probe().usable:
            return False
        self._ready.clear()
        self._stopped.clear()
        self._started = False
        self._start_error = ""
        self._failed_combos = []
        self._thread = threading.Thread(target=self._message_loop, name="viska-hotkey", daemon=True)
        self._thread.start()
        if not self._ready.wait(2.0) or not self._started:
            detail = self._start_error or "Windows hotkey thread did not start"
            self._set_status(BackendStatus("unavailable", detail, self._conflict_hint()))
            self.stop()
            return False
        detail = "active"
        fix_hint = ""
        if self._failed_combos:
            detail += "; failed: " + "; ".join(self._failed_combos)
            fix_hint = self._conflict_hint()
        self._set_status(BackendStatus("ready", detail, fix_hint))
        if self._double_tap_enabled:
            self._start_hook()
        return True

    def stop(self) -> None:
        thread = self._thread
        if thread is not None:
            if self._thread_id:
                with suppress(Exception):
                    self._user32().PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
            self._stopped.wait(1.0)
            thread.join(timeout=1.0)
            self._thread = None
            self._thread_id = 0
            self._started = False
        if self._hook is not None:
            self._hook.stop()
            self._hook = None

    def _message_loop(self) -> None:
        user32: Any = None
        registered_ids: dict[str, int] = {}
        try:
            user32 = self._user32()
            self._thread_id = int(self._kernel32().GetCurrentThreadId())
            # Explicitly create this thread's queue before the starter tries to stop it.
            message = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, _PM_NOREMOVE)
            failed: list[str] = []
            for action in _HOTKEY_ACTIONS:
                if action in ("translate", "command") and not self._combos[action]:
                    continue
                parsed = self._parsed[action]
                if parsed is None:
                    failed.append(f"{action} ({self._combos[action]}: unsupported shortcut)")
                    continue
                modifiers, virtual_key = parsed
                hotkey_id = _HOTKEY_IDS[action]
                if user32.RegisterHotKey(None, hotkey_id, modifiers | _MOD_NOREPEAT, virtual_key):
                    registered_ids[action] = hotkey_id
                else:
                    failed.append(
                        f"{action} ({self._combos[action]}: already registered by "
                        "another application)"
                    )
            self._failed_combos = failed
            if not registered_ids:
                self._start_error = "; ".join(failed) or "no hotkeys registered"
                return
            self._started = True
            self._ready.set()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message != _WM_HOTKEY:
                    continue
                for action, hotkey_id in registered_ids.items():
                    if message.wParam != hotkey_id:
                        continue
                    modifiers, virtual_key = self._parsed[action]  # type: ignore[misc]
                    if hotkey_message_matches(int(message.lParam), modifiers, virtual_key):
                        self._emit(action)
                    break
        except Exception as exc:
            self._start_error = f"Windows hotkey failed: {exc}"
        finally:
            if user32 is not None:
                for hotkey_id in registered_ids.values():
                    with suppress(Exception):
                        user32.UnregisterHotKey(None, hotkey_id)
            self._ready.set()
            self._stopped.set()

    def _emit(self, action: str) -> None:
        if action == "toggle":
            self.toggleRequested.emit()
        elif action == "alt":
            self.toggleAltRequested.emit()
        elif action == "language":
            self.languageRequested.emit()
        elif action == "translate":
            self.translateRequested.emit()
        elif action == "command":
            self.commandRequested.emit()

    # -- opt-in double-tap keyboard hook ------------------------------------

    def _start_hook(self) -> None:
        self._keys_down.clear()
        self._gestures = ModifierGestures()
        hook = _LowLevelKeyboardHook(self._on_hook_event)
        if hook.start():
            self._hook = hook
            return
        # Combos keep working; the reason for no double-tap goes in the status.
        reason = hook.error or "keyboard hook unavailable"
        current = self.status
        self._set_status(
            BackendStatus("ready", f"{current.detail}; double-tap unavailable: {reason}")
        )

    def _on_hook_event(
        self, vk: int, pressed: bool, flags: int, scan_code: int, time_ms: int
    ) -> None:
        """Pure-Python event handling: testable without any ctypes calls."""
        key = _normalize_windows_key(vk, flags, scan_code)
        if key is None:
            return
        if pressed:
            if vk in self._keys_down:
                return  # autorepeat: a key already down firing WM_KEYDOWN again
            self._keys_down.add(vk)
        else:
            self._keys_down.discard(vk)
        gesture = self._gestures.feed(key, pressed, time.monotonic())
        if gesture == "toggle":
            self.toggleRequested.emit()
        elif gesture == "alt":
            self.toggleAltRequested.emit()
        elif gesture == "language":
            self.languageRequested.emit()

    @staticmethod
    def _conflict_hint() -> str:
        return "Choose another shortcut if another application already uses it."

    # Instance-callable (not free functions) so a test can monkeypatch one
    # backend's Win32 access without touching the module-level loaders that
    # _LowLevelKeyboardHook also uses.
    @staticmethod
    def _user32() -> Any:
        return _user32()

    @staticmethod
    def _kernel32() -> Any:
        return _kernel32()


def _user32() -> Any:
    user32 = ctypes.__dict__["WinDLL"]("user32", use_last_error=True)
    _configure_user32(user32)
    return user32


def _kernel32() -> Any:
    kernel32 = ctypes.__dict__["WinDLL"]("kernel32", use_last_error=True)
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    return kernel32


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
    user32.SetWindowsHookExW.argtypes = [
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.HMODULE,
        wintypes.DWORD,
    ]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [
        wintypes.HHOOK,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.CallNextHookEx.restype = ctypes.c_long
