"""Windows hotkey backend: the translator, gesture wiring and multi-id
RegisterHotKey dispatch are pure/mockable and run on macOS CI. The actual
Win32 calls (SetWindowsHookExW, RegisterHotKey) are exercised only on a
physical Windows machine — see docs/TESTING.md.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from types import SimpleNamespace
from typing import Any

from viska.core.hotkeys.windows import (
    _LLKHF_INJECTED,
    WindowsHotkeyBackend,
    _normalize_windows_key,
    hotkey_message_matches,
    parse_windows_combo,
)


class TestNormalizeWindowsKey:
    def test_injected_events_are_ignored(self) -> None:
        # Viska's own Ctrl+V paste injection must never be observed here.
        assert _normalize_windows_key(0x56, _LLKHF_INJECTED, 0x2F) is None

    def test_left_and_right_control(self) -> None:
        assert _normalize_windows_key(0xA2, 0, 0x1D) == "left"
        assert _normalize_windows_key(0xA3, 0, 0x11D) == "right"

    def test_either_shift_key(self) -> None:
        assert _normalize_windows_key(0xA0, 0, 0x2A) == "shift"
        assert _normalize_windows_key(0xA1, 0, 0x36) == "shift"
        assert _normalize_windows_key(0x10, 0, 0x2A) == "shift"

    def test_altgr_fake_left_control_is_foreign(self) -> None:
        # Windows synthesizes a LCtrl down right before RAlt on AltGr layouts;
        # its scan code has bit 0x200 set (0x21D here) and must not count as
        # a real left-Ctrl tap.
        key = _normalize_windows_key(0xA2, 0, 0x21D)
        assert key not in ("left", "right", "shift")
        assert key is not None

    def test_right_alt_is_foreign(self) -> None:
        key = _normalize_windows_key(0xA5, 0, 0x38)
        assert key not in ("left", "right", "shift")
        assert key is not None

    def test_other_keys_pass_through_as_vk(self) -> None:
        assert _normalize_windows_key(0x44, 0, 0x20) == "vk68"  # 'D'


class TestHookEventToGesture:
    """_on_hook_event is pure Python: no ctypes call is needed to test it."""

    def test_left_double_tap_emits_toggle(self) -> None:
        backend = WindowsHotkeyBackend()
        seen: list[str] = []
        backend.toggleRequested.connect(lambda: seen.append("toggle"))
        backend._on_hook_event(0xA2, True, 0, 0x1D, 0)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 50)
        backend._on_hook_event(0xA2, True, 0, 0x1D, 150)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 200)
        assert seen == ["toggle"]

    def test_shift_held_left_double_tap_emits_alt(self) -> None:
        backend = WindowsHotkeyBackend()
        seen: list[str] = []
        backend.toggleAltRequested.connect(lambda: seen.append("alt"))
        backend._on_hook_event(0xA0, True, 0, 0x2A, 0)  # shift down, held throughout
        backend._on_hook_event(0xA2, True, 0, 0x1D, 10)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 60)
        backend._on_hook_event(0xA2, True, 0, 0x1D, 160)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 210)
        assert seen == ["alt"]

    def test_right_double_tap_emits_language(self) -> None:
        backend = WindowsHotkeyBackend()
        seen: list[str] = []
        backend.languageRequested.connect(lambda: seen.append("language"))
        backend._on_hook_event(0xA3, True, 0, 0x11D, 0)
        backend._on_hook_event(0xA3, False, 0, 0x11D, 50)
        backend._on_hook_event(0xA3, True, 0, 0x11D, 150)
        backend._on_hook_event(0xA3, False, 0, 0x11D, 200)
        assert seen == ["language"]

    def test_injected_paste_keystrokes_are_never_observed(self) -> None:
        """A left-Ctrl double-tap interleaved with Viska's own injected
        Ctrl+V must still trigger — the injected events are invisible."""
        backend = WindowsHotkeyBackend()
        seen: list[str] = []
        backend.toggleRequested.connect(lambda: seen.append("toggle"))
        backend._on_hook_event(0xA2, True, 0, 0x1D, 0)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 50)
        backend._on_hook_event(0x56, True, _LLKHF_INJECTED, 0x2F, 60)  # injected 'V'
        backend._on_hook_event(0x56, False, _LLKHF_INJECTED, 0x2F, 70)
        backend._on_hook_event(0xA2, True, 0, 0x1D, 150)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 200)
        assert seen == ["toggle"]

    def test_autorepeat_key_down_is_ignored(self) -> None:
        """A held key sends repeated WM_KEYDOWN; only the first counts."""
        backend = WindowsHotkeyBackend()
        seen: list[str] = []
        backend.toggleRequested.connect(lambda: seen.append("toggle"))
        backend._on_hook_event(0xA2, True, 0, 0x1D, 0)
        backend._on_hook_event(0xA2, True, 0, 0x1D, 5)  # autorepeat, no second press
        backend._on_hook_event(0xA2, False, 0, 0x1D, 50)
        backend._on_hook_event(0xA2, True, 0, 0x1D, 150)
        backend._on_hook_event(0xA2, False, 0, 0x1D, 200)
        assert seen == ["toggle"]


class _FakeUser32:
    """Minimal RegisterHotKey/GetMessageW double for the message loop."""

    def __init__(self, refuse_ids: set[int] | None = None) -> None:
        self.refuse_ids = refuse_ids or set()
        self.registered: list[int] = []
        self.unregistered: list[int] = []
        self._queue: list[tuple[int, int, int]] = []
        self._sent = False

    def queue_hotkey(self, hotkey_id: int, modifiers: int, virtual_key: int) -> None:
        lparam = (modifiers & 0xFFFF) | ((virtual_key & 0xFFFF) << 16)
        self._queue.append((0x0312, hotkey_id, lparam))  # WM_HOTKEY

    def PeekMessageW(self, *_args: Any) -> int:
        return 0

    def RegisterHotKey(self, _hwnd: Any, hotkey_id: int, _mods: int, _vk: int) -> bool:
        self.registered.append(hotkey_id)
        return hotkey_id not in self.refuse_ids

    def UnregisterHotKey(self, _hwnd: Any, hotkey_id: int) -> bool:
        self.unregistered.append(hotkey_id)
        return True

    def PostThreadMessageW(self, *_args: Any) -> bool:
        return True

    def GetMessageW(self, msg_ptr: Any, *_args: Any) -> int:
        if not self._queue:
            return 0  # end the loop, like WM_QUIT
        message, wparam, lparam = self._queue.pop(0)
        msg = ctypes.cast(msg_ptr, ctypes.POINTER(wintypes.MSG)).contents
        msg.message = message
        msg.wParam = wparam
        msg.lParam = lparam
        return 1


class _FakeKernel32:
    def GetCurrentThreadId(self) -> int:
        return 1234


class TestMultiHotkeyDispatch:
    """Mock the Win32 layer the way test_hotkeys.py mocks backends: swap the
    module-level loaders, never touch real ctypes/Win32 calls."""

    def _install_fakes(self, monkeypatch, user32: _FakeUser32) -> None:
        import viska.core.hotkeys.windows as windows_mod

        monkeypatch.setattr(windows_mod, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(windows_mod, "_user32", lambda: user32)
        monkeypatch.setattr(windows_mod, "_kernel32", lambda: _FakeKernel32())

    def test_all_three_combos_register_and_dispatch(self, monkeypatch, qapp, qtbot) -> None:
        backend = WindowsHotkeyBackend(
            toggle_combo="ctrl+alt+d",
            alt_combo="ctrl+alt+shift+d",
            language_combo="ctrl+alt+shift+l",
        )
        user32 = _FakeUser32()
        toggle_mods, toggle_vk = parse_windows_combo("ctrl+alt+d")
        alt_mods, alt_vk = parse_windows_combo("ctrl+alt+shift+d")
        lang_mods, lang_vk = parse_windows_combo("ctrl+alt+shift+l")
        user32.queue_hotkey(0x5649, toggle_mods, toggle_vk)
        user32.queue_hotkey(0x564A, alt_mods, alt_vk)
        user32.queue_hotkey(0x564B, lang_mods, lang_vk)
        self._install_fakes(monkeypatch, user32)

        # The messages are delivered on the backend's own thread; PySide6
        # queues them to the test thread, so waitSignals pumps the event
        # loop until all three (in order) arrive instead of racing them.
        with qtbot.waitSignals(
            [backend.toggleRequested, backend.toggleAltRequested, backend.languageRequested],
            timeout=2000,
            order="strict",
        ):
            assert backend.start()
        backend.stop()

        assert sorted(user32.registered) == [0x5649, 0x564A, 0x564B]
        assert sorted(user32.unregistered) == [0x5649, 0x564A, 0x564B]

    def test_one_failed_registration_does_not_block_the_others(
        self, monkeypatch, qapp, qtbot
    ) -> None:
        backend = WindowsHotkeyBackend(
            toggle_combo="ctrl+alt+d",
            alt_combo="ctrl+alt+shift+d",
            language_combo="ctrl+alt+shift+l",
        )
        user32 = _FakeUser32(refuse_ids={0x564A})  # "alt" already taken
        toggle_mods, toggle_vk = parse_windows_combo("ctrl+alt+d")
        user32.queue_hotkey(0x5649, toggle_mods, toggle_vk)
        self._install_fakes(monkeypatch, user32)

        seen: list[str] = []
        backend.toggleAltRequested.connect(lambda: seen.append("alt"))

        with qtbot.waitSignal(backend.toggleRequested, timeout=2000):
            assert backend.start()
        assert "alt" in backend.status.detail  # which combo failed is reported
        backend.stop()

        assert seen == []


class TestParseAndMatch:
    def test_parse_windows_combo(self) -> None:
        assert parse_windows_combo("ctrl+alt+d") is not None
        assert parse_windows_combo("ctrl+alt+shift+d") is not None
        assert parse_windows_combo("just-a-key") is None

    def test_hotkey_message_matches_rejects_unconfigured_modifier(self) -> None:
        modifiers, vk = parse_windows_combo("ctrl+alt+d")
        lparam = modifiers | (vk << 16)
        assert hotkey_message_matches(lparam, modifiers, vk)
        extra_modifier_lparam = (modifiers | 0x0004) | (vk << 16)  # + Shift
        assert not hotkey_message_matches(extra_modifier_lparam, modifiers, vk)
