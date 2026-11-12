"""ShortcutField: Qt key events → Viska's combo strings, per platform."""

import pytest
from PySide6.QtCore import Qt

from viska.core.hotkeys.macos import _parse_fallback_combo
from viska.core.hotkeys.manager import _portal_trigger
from viska.core.hotkeys.shortcut_capture import (
    ShortcutCapture,
    capture,
    same_combo,
)
from viska.core.hotkeys.windows import parse_windows_combo
from viska.core.hotkeys.x11 import parse_combo

K = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier.value
ALT = Qt.KeyboardModifier.AltModifier.value
SHIFT = Qt.KeyboardModifier.ShiftModifier.value
META = Qt.KeyboardModifier.MetaModifier.value


def combo(key, mods=0, platform="linux", vk=0, scan=0) -> str:
    result = capture(key.value, mods, platform, vk, scan)
    assert result.error == "", result
    return result.combo


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_letters_digits_and_modifier_order(platform) -> None:
    assert combo(K.Key_D, CTRL | ALT, platform) == "ctrl+alt+d"
    assert combo(K.Key_L, SHIFT | ALT | CTRL, platform) == "ctrl+alt+shift+l"
    assert combo(K.Key_7, CTRL | ALT, platform) == "ctrl+alt+7"
    assert combo(K.Key_K, META | SHIFT, platform) == "shift+super+k"


def test_function_keys_with_and_without_modifiers() -> None:
    assert combo(K.Key_F1) == "f1"
    assert combo(K.Key_F12) == "f12"
    assert combo(K.Key_F24) == "f24"
    assert combo(K.Key_F5, CTRL | SHIFT) == "ctrl+shift+f5"


def test_space_arrows_and_enter() -> None:
    assert combo(K.Key_Space, CTRL | SHIFT) == "ctrl+shift+space"
    assert combo(K.Key_Up, CTRL | ALT) == "ctrl+alt+up"
    assert combo(K.Key_Down, CTRL | ALT) == "ctrl+alt+down"
    assert combo(K.Key_Left, ALT | SHIFT) == "alt+shift+left"
    assert combo(K.Key_Right, META) == "super+right"
    assert combo(K.Key_Return, CTRL) == "ctrl+enter"
    assert combo(K.Key_Enter, CTRL) == "ctrl+enter"


def test_macos_maps_command_and_control() -> None:
    # Qt on macOS: ControlModifier is ⌘, MetaModifier is ⌃.
    assert combo(K.Key_D, CTRL | SHIFT, "macos") == "cmd+shift+d"
    assert combo(K.Key_D, CTRL | ALT | SHIFT, "macos") == "cmd+alt+shift+d"
    assert combo(K.Key_L, META | ALT | SHIFT, "macos") == "ctrl+alt+shift+l"
    assert combo(K.Key_Space, META | CTRL, "macos") == "ctrl+cmd+space"
    for value in ("cmd+shift+d", "cmd+alt+shift+d", "ctrl+cmd+space", "f5", "cmd+up"):
        assert _parse_fallback_combo(value) is not None, value


def test_shifted_digit_falls_back_to_the_physical_key() -> None:
    # Shift+1 arrives as "!" on US and Swedish layouts.
    assert combo(K.Key_Exclam, CTRL | SHIFT, "linux", scan=10) == "ctrl+shift+1"
    assert combo(K.Key_Exclam, CTRL | SHIFT, "windows", vk=0x31) == "ctrl+shift+1"
    assert combo(K.Key_Exclam, CTRL | SHIFT, "windows", scan=0x02) == "ctrl+shift+1"
    assert combo(K.Key_Exclam, CTRL | SHIFT, "macos", vk=18) == "cmd+shift+1"


def test_rejections() -> None:
    assert capture(K.Key_Escape.value, 0, "linux").error == "cancel"
    pending = capture(K.Key_Control.value, CTRL, "linux")
    assert pending.error == "pending" and pending.modifiers == ("ctrl",)
    assert capture(K.Key_Shift.value, SHIFT | ALT, "linux").modifiers == ("alt", "shift")
    # X11 reports the state before the press: the key's own flag is added.
    assert capture(K.Key_Control.value, 0, "linux").modifiers == ("ctrl",)
    assert capture(K.Key_Control.value, 0, "macos").modifiers == ("cmd",)
    assert capture(K.Key_Meta.value, ALT, "linux").modifiers == ("alt", "super")
    assert capture(K.Key_D.value, 0, "linux").error == "needs_modifier"
    assert capture(K.Key_Space.value, 0, "linux").error == "needs_modifier"
    assert capture(K.Key_Aring.value, CTRL, "linux").error == "unsupported"
    assert capture(K.Key_Home.value, CTRL, "linux").error == "unsupported"


@pytest.mark.parametrize(
    "value",
    ["ctrl+alt+d", "ctrl+shift+space", "ctrl+alt+7", "f9", "ctrl+alt+up", "shift+super+k",
     "ctrl+shift+f5", "ctrl+enter"],
)
def test_every_recorded_combo_parses_on_linux_and_windows(value) -> None:
    mods, key = parse_combo(value)
    assert key and key not in mods
    assert parse_windows_combo(value) is not None
    assert "+" not in _portal_trigger(value).split("+")[-1]


def test_backend_key_tables_for_new_keys() -> None:
    assert parse_windows_combo("f9") == (0, 0x78)
    assert parse_windows_combo("ctrl+f24") == (0x0002, 0x87)
    assert parse_windows_combo("ctrl+alt+up") == (0x0003, 0x26)
    assert parse_windows_combo("d") is None
    assert _parse_fallback_combo("f5") == (0, 96)
    assert _parse_fallback_combo("d") is None
    assert _portal_trigger("ctrl+alt+f5") == "CTRL+ALT+F5"
    assert _portal_trigger("super+up") == "SUPER+Up"


def test_same_combo_ignores_order_case_and_aliases() -> None:
    assert same_combo("ctrl+alt+d", "Alt+Ctrl+D", "linux")
    assert same_combo("control+option+d", "ctrl+alt+d", "macos")
    assert same_combo("super+shift+d", "cmd+shift+d", "macos")
    assert not same_combo("super+shift+d", "cmd+shift+d", "linux")
    assert same_combo("win+k", "super+k", "windows")
    assert not same_combo("ctrl+alt+d", "ctrl+alt+shift+d", "linux")
    assert not same_combo("", "", "linux")


def test_qml_bridge(qapp) -> None:
    bridge = ShortcutCapture(platform="linux")
    result = bridge.capture(K.Key_D.value, CTRL | ALT, 0)
    assert result == {"combo": "ctrl+alt+d", "error": "", "modifiers": "ctrl+alt"}
    assert bridge.modifierText(CTRL | SHIFT) == "ctrl+shift"
    assert bridge.sameCombo("ctrl+alt+d", "alt+ctrl+d")
    states: list[bool] = []
    bridge.listeningChanged.connect(states.append)
    bridge.setListening(True)
    bridge.setListening(True)  # no change, no second signal
    bridge.setListening(False)
    assert states == [True, False]
