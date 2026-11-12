"""Turn a key press captured in the settings UI into Viska's combo format.

Viska stores shortcuts as lowercase, ``+``-separated strings such as
``ctrl+alt+d`` or ``cmd+shift+space`` (see the backends' parsers). The
settings window records a combo from a Qt key event instead of making
people type that format; this module does the translation so it can be
unit-tested with real Qt constants and shared by every platform.

Accepted: one or more modifiers plus one ordinary key, or a lone F1–F24.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal, Slot
from PySide6.QtGui import QKeyEvent

_KEY = Qt.Key
_MOD = Qt.KeyboardModifier

# Order matches the shipped defaults ("ctrl+alt+shift+l", "cmd+alt+shift+d").
_MODIFIER_ORDER = ("ctrl", "cmd", "alt", "shift", "super")

_MODIFIER_KEYS = {
    _KEY.Key_Control.value,
    _KEY.Key_Shift.value,
    _KEY.Key_Alt.value,
    _KEY.Key_AltGr.value,
    _KEY.Key_Meta.value,
    _KEY.Key_Super_L.value,
    _KEY.Key_Super_R.value,
    _KEY.Key_Hyper_L.value,
    _KEY.Key_Hyper_R.value,
    _KEY.Key_CapsLock.value,
    _KEY.Key_NumLock.value,
}

_NAMED_KEYS = {
    _KEY.Key_Space.value: "space",
    _KEY.Key_Tab.value: "tab",
    _KEY.Key_Return.value: "enter",
    _KEY.Key_Enter.value: "enter",
    _KEY.Key_Up.value: "up",
    _KEY.Key_Down.value: "down",
    _KEY.Key_Left.value: "left",
    _KEY.Key_Right.value: "right",
}

_F1 = _KEY.Key_F1.value
_F24 = _KEY.Key_F24.value

# Fallbacks from the native key for layouts where Shift changes Qt's key
# (Shift+1 arrives as "!" on US and Swedish layouts).
# macOS: Carbon virtual key codes (same table as the macOS backend).
_MAC_VIRTUAL_KEYS = {
    0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v",
    11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t", 18: "1", 19: "2",
    20: "3", 21: "4", 22: "6", 23: "5", 25: "9", 26: "7", 28: "8", 29: "0", 31: "o",
    32: "u", 34: "i", 35: "p", 37: "l", 38: "j", 40: "k", 45: "n", 46: "m",
}
# Linux (xcb/wayland): native scan code is the XKB keycode = evdev code + 8.
_LINUX_SCAN_DIGITS = {10 + i: str((i + 1) % 10) for i in range(10)}
# Windows: PC set-1 scan codes for the same digit row.
_WINDOWS_SCAN_DIGITS = {2 + i: str((i + 1) % 10) for i in range(10)}


@dataclass(frozen=True)
class CaptureResult:
    """``combo`` is set on success; otherwise ``error`` says why not.

    Errors: ``pending`` (only modifiers so far — keep listening),
    ``cancel`` (Esc), ``needs_modifier`` (ordinary key without a
    modifier), ``unsupported`` (a key Viska's backends cannot bind).
    """

    combo: str = ""
    error: str = ""
    modifiers: tuple[str, ...] = ()


def current_platform() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    return "linux"


def modifier_names(modifiers: int, platform: str) -> tuple[str, ...]:
    """Qt modifier flags → Viska modifier names, in canonical order.

    On macOS Qt reports Command as ControlModifier and Control as
    MetaModifier; the macOS backend expects ``cmd`` and ``ctrl``.
    """
    names: set[str] = set()
    if modifiers & _MOD.ControlModifier.value:
        names.add("cmd" if platform == "macos" else "ctrl")
    if modifiers & _MOD.MetaModifier.value:
        names.add("ctrl" if platform == "macos" else "super")
    if modifiers & _MOD.AltModifier.value:
        names.add("alt")
    if modifiers & _MOD.ShiftModifier.value:
        names.add("shift")
    return tuple(name for name in _MODIFIER_ORDER if name in names)


def key_name(key: int, platform: str, native_virtual_key: int = 0,
             native_scan_code: int = 0) -> str:
    """Viska's name for one non-modifier key, or "" if it has none."""
    if _KEY.Key_A.value <= key <= _KEY.Key_Z.value:
        return chr(key).lower()
    if _KEY.Key_0.value <= key <= _KEY.Key_9.value:
        return chr(key)
    if _F1 <= key <= _F24:
        return f"f{key - _F1 + 1}"
    named = _NAMED_KEYS.get(key)
    if named:
        return named
    # Shift (or a non-US layout) turned the key into a symbol; fall back to
    # the physical key where the platform tells us which one it was.
    if platform == "macos":
        return _MAC_VIRTUAL_KEYS.get(native_virtual_key, "")
    if platform == "windows":
        if 0x30 <= native_virtual_key <= 0x39 or 0x41 <= native_virtual_key <= 0x5A:
            return chr(native_virtual_key).lower()
        # Set-1 scan codes 0x02–0x0B are the digit row 1…0.
        return _WINDOWS_SCAN_DIGITS.get(native_scan_code, "")
    return _LINUX_SCAN_DIGITS.get(native_scan_code, "")


# The press of a modifier key itself may not carry its own flag yet (X11
# reports the state before the press); add it so the preview is right.
_OWN_MODIFIER = {
    _KEY.Key_Control.value: _MOD.ControlModifier.value,
    _KEY.Key_Shift.value: _MOD.ShiftModifier.value,
    _KEY.Key_Alt.value: _MOD.AltModifier.value,
    _KEY.Key_Meta.value: _MOD.MetaModifier.value,
    _KEY.Key_Super_L.value: _MOD.MetaModifier.value,
    _KEY.Key_Super_R.value: _MOD.MetaModifier.value,
}


def capture(key: int, modifiers: int, platform: str, native_virtual_key: int = 0,
            native_scan_code: int = 0) -> CaptureResult:
    modifiers |= _OWN_MODIFIER.get(key, 0)
    mods = modifier_names(modifiers, platform)
    if key == _KEY.Key_Escape.value and not mods:
        return CaptureResult(error="cancel")
    if key in _MODIFIER_KEYS or key in (0, _KEY.Key_unknown.value):
        return CaptureResult(error="pending", modifiers=mods)
    name = key_name(key, platform, native_virtual_key, native_scan_code)
    if not name:
        return CaptureResult(error="unsupported", modifiers=mods)
    is_function_key = _F1 <= key <= _F24
    if not mods and not is_function_key:
        return CaptureResult(error="needs_modifier")
    return CaptureResult(combo="+".join((*mods, name)), modifiers=mods)


_ALIASES = {
    "control": "ctrl",
    "option": "alt",
    "command": "cmd",
    "meta": "super",
    "win": "super",
    "return": "enter",
    "escape": "esc",
}


def canonical(combo: str, platform: str) -> frozenset[str]:
    """Order- and alias-insensitive identity of a combo string."""
    parts = set()
    for raw in combo.split("+"):
        part = raw.strip().lower()
        if not part:
            continue
        part = _ALIASES.get(part, part)
        if platform == "macos" and part == "super":
            part = "cmd"  # the macOS backend reads super as Command
        parts.add(part)
    return frozenset(parts)


def same_combo(first: str, second: str, platform: str) -> bool:
    a = canonical(first, platform)
    return bool(a) and a == canonical(second, platform)


class ShortcutCapture(QObject):
    """QML bridge used by the settings' ShortcutField.

    QML's KeyEvent carries no native virtual key, which macOS and Windows
    need when Shift turns a digit into a symbol; while a field is listening
    an application event filter remembers it from the real QKeyEvent.
    """

    # True while a field records; the app mutes the global hotkeys meanwhile.
    listeningChanged = Signal(bool)

    def __init__(self, parent: QObject | None = None, platform: str | None = None) -> None:
        super().__init__(parent)
        self._platform = platform or current_platform()
        self._listening = False
        self._native_virtual_key = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            self._native_virtual_key = int(event.nativeVirtualKey())
        return False

    @Slot(bool)
    def setListening(self, listening: bool) -> None:  # noqa: N802
        app = QCoreApplication.instance()
        if app is None or listening == self._listening:
            return
        self._listening = listening
        self._native_virtual_key = 0
        if listening:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
        self.listeningChanged.emit(listening)

    @Slot(int, int, int, result="QVariantMap")
    def capture(self, key: int, modifiers: int, native_scan_code: int) -> dict[str, Any]:
        result = capture(
            key, modifiers, self._platform, self._native_virtual_key, native_scan_code
        )
        return {
            "combo": result.combo,
            "error": result.error,
            "modifiers": "+".join(result.modifiers),
        }

    @Slot(int, result=str)
    def modifierText(self, modifiers: int) -> str:  # noqa: N802
        """Held modifiers in combo form, e.g. "ctrl+shift" (for the live preview)."""
        return "+".join(modifier_names(modifiers, self._platform))

    @Slot(str, str, result=bool)
    def sameCombo(self, first: str, second: str) -> bool:  # noqa: N802
        return same_combo(first, second, self._platform)
