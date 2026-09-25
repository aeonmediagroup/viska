"""Unit tests for the macOS Quartz hotkey backend's portable logic."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from viska.core.hotkeys.macos import (
    _FLAG_COMMAND,
    _FLAG_CONTROL,
    _FLAG_OPTION,
    _FLAG_SHIFT,
    MacOSHotkeyBackend,
    _MacOSComboDetector,
    _MacOSGestureDetector,
    _parse_fallback_combo,
)


class TestMacOSGestureDetector:
    # Shift is deliberately excluded here: holding it through a left-Command
    # double-tap is now the "alt" gesture, not a cancelling chord (see
    # test_shift_held_through_left_command_gives_alt below). Control, Option
    # and a simultaneous right Command still cancel it.
    @pytest.mark.parametrize("keycode,modifier", [
        (59, _FLAG_CONTROL), (58, _FLAG_OPTION), (54, _FLAG_COMMAND),
    ])
    def test_modifier_released_before_command_still_cancels_gesture(self, keycode, modifier):
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        detector.feed(12, keycode, _FLAG_COMMAND | modifier, 0.01)
        detector.feed(12, keycode, _FLAG_COMMAND, 0.02)
        assert not detector.feed(12, 55, 0, 0.05)
        detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        assert not detector.feed(12, 55, 0, 0.15)
        detector.feed(12, 55, _FLAG_COMMAND, 0.20)
        assert detector.feed(12, 55, 0, 0.25)  # two subsequent clean taps recover

    def test_shift_between_taps_cancels(self):
        """Only Shift held through the whole gesture selects "alt"; touching
        Shift mid-gesture is a chord (e.g. a layout switch) and cancels."""
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        detector.feed(12, 55, 0, 0.05)
        detector.feed(12, 56, _FLAG_SHIFT, 0.06)
        detector.feed(12, 56, 0, 0.07)
        detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        assert detector.feed(12, 55, 0, 0.15) is None

    def test_double_command_right_after_typing_toggles(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(10, 0, 0, 0.00)  # keyDown "a"
        detector.feed(11, 0, 0, 0.02)  # keyUp "a"
        detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        detector.feed(12, 55, 0, 0.15)
        detector.feed(12, 55, _FLAG_COMMAND, 0.25)
        assert detector.feed(12, 55, 0, 0.30) == "toggle"

    def test_held_right_command_prevents_bare_left_command_taps(self):
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(12, 54, _FLAG_COMMAND, 0.00)
        detector.feed(12, 55, _FLAG_COMMAND, 0.01)
        assert not detector.feed(12, 55, _FLAG_COMMAND, 0.05)
        detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        assert not detector.feed(12, 55, _FLAG_COMMAND, 0.15)

    def test_clean_double_left_command_toggles(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        assert not detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        assert not detector.feed(12, 55, 0, 0.05)
        assert not detector.feed(12, 55, _FLAG_COMMAND, 0.15)
        assert detector.feed(12, 55, 0, 0.20) == "toggle"

    def test_shift_held_through_left_command_gives_alt(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(12, 56, _FLAG_SHIFT, -0.10)  # Shift held before the taps start
        assert not detector.feed(12, 55, _FLAG_SHIFT | _FLAG_COMMAND, 0.00)
        assert not detector.feed(12, 55, _FLAG_SHIFT, 0.05)
        assert not detector.feed(12, 55, _FLAG_SHIFT | _FLAG_COMMAND, 0.15)
        assert detector.feed(12, 55, _FLAG_SHIFT, 0.20) == "alt"

    def test_double_right_command_switches_language(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        assert not detector.feed(12, 54, _FLAG_COMMAND, 0.00)
        assert not detector.feed(12, 54, 0, 0.05)
        assert not detector.feed(12, 54, _FLAG_COMMAND, 0.15)
        assert detector.feed(12, 54, 0, 0.20) == "language"

    def test_foreign_key_makes_double_command_impure(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        detector.feed(10, 8, _FLAG_COMMAND, 0.02)  # Command+C
        detector.feed(11, 8, _FLAG_COMMAND, 0.04)
        detector.feed(12, 55, 0, 0.05)
        detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        assert not detector.feed(12, 55, 0, 0.16)

    def test_command_shift_chord_during_tap_cancels(self) -> None:
        """Pressing Shift while Command is down is a ⌘⇧ shortcut chord, not
        the "alt" gesture — see test_shift_held_through_left_command_gives_alt."""
        detector = _MacOSGestureDetector("cmd+shift+d")
        detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        detector.feed(12, 56, _FLAG_COMMAND | _FLAG_SHIFT, 0.02)  # Command+Shift
        detector.feed(12, 55, _FLAG_SHIFT, 0.05)
        detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        assert detector.feed(12, 55, 0, 0.16) is None

    def test_double_control_does_not_toggle(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        assert not detector.feed(12, 59, _FLAG_CONTROL, 0.00)
        assert not detector.feed(12, 59, 0, 0.05)
        assert not detector.feed(12, 59, _FLAG_CONTROL, 0.15)
        assert not detector.feed(12, 59, 0, 0.20)

    def test_caps_lock_does_not_toggle(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        caps_lock = 1 << 16
        assert not detector.feed(12, 57, caps_lock, 0.00)
        assert not detector.feed(12, 57, 0, 0.05)
        assert not detector.feed(12, 57, caps_lock, 0.15)
        assert not detector.feed(12, 57, 0, 0.20)

    def test_disabled_double_command_keeps_fallback_combo(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d", double_tap_enabled=False)
        detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        assert not detector.feed(12, 55, 0, 0.05)
        detector.feed(12, 55, _FLAG_COMMAND, 0.15)
        assert not detector.feed(12, 55, 0, 0.20)
        assert detector.feed(10, 2, _FLAG_COMMAND | _FLAG_SHIFT, 0.30)

    def test_fallback_combo_triggers_once_per_key_press(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        flags = _FLAG_COMMAND | _FLAG_SHIFT
        assert detector.feed(10, 2, flags, 0.00)
        assert not detector.feed(10, 2, flags, 0.01)  # key repeat
        assert not detector.feed(11, 2, flags, 0.02)
        assert detector.feed(10, 2, flags, 0.10)

    def test_combo_requires_all_configured_modifiers(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        assert not detector.feed(10, 2, _FLAG_COMMAND, 0.00)

    def test_combo_rejects_extra_shortcut_modifier(self) -> None:
        detector = _MacOSGestureDetector("cmd+shift+d")
        assert not detector.feed(10, 2, _FLAG_COMMAND | _FLAG_SHIFT | _FLAG_OPTION, 0.00)

    def test_combo_parser_accepts_common_aliases(self) -> None:
        assert _parse_fallback_combo("command+shift+d") == (_FLAG_COMMAND | _FLAG_SHIFT, 2)
        assert _parse_fallback_combo("cmd+shift+space") == (_FLAG_COMMAND | _FLAG_SHIFT, 49)
        assert _parse_fallback_combo("cmd+shift") is None


def test_language_chord_is_exact_and_fires_once_per_press() -> None:
    detector = _MacOSComboDetector("ctrl+alt+shift+l")
    flags = _FLAG_CONTROL | _FLAG_OPTION | _FLAG_SHIFT
    assert not detector.feed(10, 37, _FLAG_CONTROL | _FLAG_OPTION)
    assert not detector.feed(10, 37, flags | _FLAG_COMMAND)
    assert detector.feed(10, 37, flags)
    assert not detector.feed(10, 37, flags)
    assert not detector.feed(11, 37, flags)
    assert detector.feed(10, 37, flags)


def test_alt_combo_fires_once_per_press() -> None:
    detector = _MacOSComboDetector("cmd+alt+shift+d")
    flags = _FLAG_COMMAND | _FLAG_OPTION | _FLAG_SHIFT
    assert not detector.feed(10, 2, _FLAG_COMMAND | _FLAG_SHIFT)  # missing Option
    assert detector.feed(10, 2, flags)
    assert not detector.feed(10, 2, flags)  # key repeat
    assert not detector.feed(11, 2, flags)
    assert detector.feed(10, 2, flags)


class TestMacOSBackendGestures:
    """MacOSHotkeyBackend wiring from a gesture/combo result to a signal."""

    def test_left_double_tap_emits_toggle(self, qapp, qtbot) -> None:
        backend = MacOSHotkeyBackend()
        with qtbot.waitSignal(backend.toggleRequested, timeout=1000):
            backend._handle_key_event(12, 55, _FLAG_COMMAND, 0.00)
            backend._handle_key_event(12, 55, 0, 0.05)
            backend._handle_key_event(12, 55, _FLAG_COMMAND, 0.15)
            backend._handle_key_event(12, 55, 0, 0.20)

    def test_shift_left_double_tap_emits_toggle_alt(self, qapp, qtbot) -> None:
        backend = MacOSHotkeyBackend()
        with qtbot.waitSignal(backend.toggleAltRequested, timeout=1000):
            backend._handle_key_event(12, 56, _FLAG_SHIFT, 0.00)
            backend._handle_key_event(12, 55, _FLAG_SHIFT | _FLAG_COMMAND, 0.01)
            backend._handle_key_event(12, 55, _FLAG_SHIFT, 0.05)
            backend._handle_key_event(12, 55, _FLAG_SHIFT | _FLAG_COMMAND, 0.15)
            backend._handle_key_event(12, 55, _FLAG_SHIFT, 0.20)

    def test_alt_combo_emits_toggle_alt(self, qapp, qtbot) -> None:
        backend = MacOSHotkeyBackend()
        flags = _FLAG_COMMAND | _FLAG_OPTION | _FLAG_SHIFT
        with qtbot.waitSignal(backend.toggleAltRequested, timeout=1000):
            backend._handle_key_event(10, 2, flags, 0.00)

    def test_right_double_tap_emits_language(self, qapp, qtbot) -> None:
        backend = MacOSHotkeyBackend()
        with qtbot.waitSignal(backend.languageRequested, timeout=1000):
            backend._handle_key_event(12, 54, _FLAG_COMMAND, 0.00)
            backend._handle_key_event(12, 54, 0, 0.05)
            backend._handle_key_event(12, 54, _FLAG_COMMAND, 0.15)
            backend._handle_key_event(12, 54, 0, 0.20)

    def test_probe_rejects_unsupported_alt_combo(self, monkeypatch, qapp) -> None:
        # The combo check follows the platform check, so pin the platform: CI runs on Linux.
        monkeypatch.setattr("viska.core.hotkeys.macos.sys.platform", "darwin")
        backend = MacOSHotkeyBackend(alt_combo="cmd+alt+shift")
        status = backend.probe()
        assert status.state == "unavailable"
        assert "alt combo" in status.detail


class TestMacOSProbe:
    def test_disabled_tap_discards_incomplete_gesture(self, qapp):
        backend = MacOSHotkeyBackend()
        backend._tap = object()
        calls = []
        quartz = SimpleNamespace(CGEventTapEnable=lambda *_args: calls.append("enable"))
        backend._detector.feed(12, 55, _FLAG_COMMAND, 0.00)
        backend._detector.feed(12, 55, 0, 0.05)
        backend._event_callback(quartz, None, -1, None, None)
        backend._detector.feed(12, 55, _FLAG_COMMAND, 0.10)
        assert not backend._detector.feed(12, 55, 0, 0.15)
        assert calls == ["enable"]

    def test_disabled_tap_discards_fallback_key_down(self, qapp):
        backend = MacOSHotkeyBackend()
        backend._tap = object()
        quartz = SimpleNamespace(CGEventTapEnable=lambda *_args: None)
        flags = _FLAG_COMMAND | _FLAG_SHIFT
        assert backend._detector.feed(10, 2, flags, 0.00)
        backend._event_callback(quartz, None, -1, None, None)
        assert backend._detector.feed(10, 2, flags, 0.10)

    def test_failed_tap_reenable_is_reported(self, qapp):
        backend = MacOSHotkeyBackend()
        backend._tap = object()
        quartz = SimpleNamespace(
            CGEventTapEnable=lambda *_args: None,
            CGEventTapIsEnabled=lambda *_args: False,
        )
        backend._event_callback(quartz, None, -1, None, None)
        assert backend.status.state == "unavailable"
        assert "Input Monitoring" in backend.status.fix_hint

    def test_stopped_backend_does_not_reenable_tap(self, qapp):
        backend = MacOSHotkeyBackend()
        backend._tap = object()
        backend.stop()
        calls = []
        quartz = SimpleNamespace(CGEventTapEnable=lambda *_args: calls.append("enable"))
        backend._event_callback(quartz, None, -1, None, None)
        assert calls == []

    def test_probe_is_unavailable_off_macos(self, monkeypatch, qapp) -> None:
        monkeypatch.setattr("viska.core.hotkeys.macos.sys.platform", "linux")
        status = MacOSHotkeyBackend().probe()
        assert status.state == "unavailable"
        assert "macOS" in status.detail

    def test_probe_reports_input_monitoring_fix_hint(self, monkeypatch, qapp) -> None:
        quartz = SimpleNamespace(CGPreflightListenEventAccess=lambda: False)
        monkeypatch.setattr("viska.core.hotkeys.macos.sys.platform", "darwin")
        monkeypatch.setattr("viska.core.hotkeys.macos._load_quartz", lambda: quartz)
        status = MacOSHotkeyBackend().probe()
        assert status.state == "unavailable"
        assert "Input Monitoring" in status.fix_hint

    def test_request_access_uses_quartz_api_and_reprobes(self, monkeypatch, qapp) -> None:
        calls: list[str] = []
        quartz = SimpleNamespace(
            CGRequestListenEventAccess=lambda: calls.append("request"),
            CGPreflightListenEventAccess=lambda: True,
        )
        monkeypatch.setattr("viska.core.hotkeys.macos.sys.platform", "darwin")
        monkeypatch.setattr("viska.core.hotkeys.macos._load_quartz", lambda: quartz)
        status = MacOSHotkeyBackend().request_input_monitoring_access()
        assert calls == ["request"]
        assert status.state == "ready"

    def test_start_never_raises_when_event_tap_setup_fails(self, monkeypatch, qapp) -> None:
        quartz = SimpleNamespace(CGPreflightListenEventAccess=lambda: True)
        monkeypatch.setattr("viska.core.hotkeys.macos.sys.platform", "darwin")
        monkeypatch.setattr("viska.core.hotkeys.macos._load_quartz", lambda: quartz)
        backend = MacOSHotkeyBackend()
        assert not backend.start()
        assert backend.status.state == "unavailable"
        backend.stop()
        backend.stop()
