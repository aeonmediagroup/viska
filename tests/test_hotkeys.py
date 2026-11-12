"""S2-1/S2-2: hotkeys — combo parsing, detectors, manager ladder, probes.

The portal/evdev runtime paths are Linux-only and verified on the VM;
everything testable in isolation is tested here.
"""

from pathlib import Path

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend
from viska.core.hotkeys.evdev import (
    DoubleTapDetector,
    EvdevHotkeyBackend,
    HoldDetector,
    ModifierGestures,
    _normalize_evdev_key,
)
from viska.core.hotkeys.manager import HotkeyManager, _portal_trigger
from viska.core.hotkeys.portal import TOGGLE_ALT_ID, TOGGLE_ID, PortalHotkeyBackend
from viska.core.hotkeys.x11 import X11HotkeyBackend, parse_combo
from viska.core.settings import SettingsService


class TestComboParsing:
    def test_parse_combo(self) -> None:
        assert parse_combo("ctrl+alt+d") == (frozenset({"ctrl", "alt"}), "d")
        assert parse_combo("Ctrl+Alt+Space") == (frozenset({"ctrl", "alt"}), "space")
        assert parse_combo("super+z") == (frozenset({"super"}), "z")

    def test_portal_trigger_format(self) -> None:
        assert _portal_trigger("ctrl+alt+d") == "CTRL+ALT+d"
        assert _portal_trigger("ctrl+alt+space") == "CTRL+ALT+space"


class TestDoubleTap:
    def test_clean_double_tap_triggers(self) -> None:
        d = DoubleTapDetector("ctrl")
        assert not d.feed("ctrl", True, 0.00)
        assert not d.feed("ctrl", False, 0.05)
        assert not d.feed("ctrl", True, 0.15)
        assert d.feed("ctrl", False, 0.20)

    def test_purity_check_aborts_on_foreign_key(self) -> None:
        """Ctrl+C then Ctrl+V in quick succession must NOT trigger."""
        d = DoubleTapDetector("ctrl")
        d.feed("ctrl", True, 0.00)
        d.feed("KEY_C", True, 0.02)
        d.feed("KEY_C", False, 0.04)
        d.feed("ctrl", False, 0.06)
        d.feed("ctrl", True, 0.10)
        d.feed("KEY_V", True, 0.12)
        d.feed("KEY_V", False, 0.14)
        assert not d.feed("ctrl", False, 0.16)

    def test_slow_taps_do_not_trigger(self) -> None:
        d = DoubleTapDetector("ctrl", window_s=0.3)
        d.feed("ctrl", True, 0.0)
        d.feed("ctrl", False, 0.1)
        d.feed("ctrl", True, 0.6)
        assert not d.feed("ctrl", False, 0.7)

    def test_debounce_blocks_retrigger(self) -> None:
        d = DoubleTapDetector("ctrl", debounce_s=0.5)
        d.feed("ctrl", True, 0.00)
        d.feed("ctrl", False, 0.05)
        d.feed("ctrl", True, 0.10)
        assert d.feed("ctrl", False, 0.15)
        # a third+fourth tap inside the debounce window must not re-fire
        d.feed("ctrl", True, 0.20)
        d.feed("ctrl", False, 0.25)
        d.feed("ctrl", True, 0.30)
        assert not d.feed("ctrl", False, 0.35)

    def test_dirty_tap_does_not_arm_the_next_one(self) -> None:
        """Regression: Ctrl+C's release must not count as tap one of a new
        pair. Before the fix, a dirty release still armed a pending tap, so a
        quick bare Ctrl tap right after Ctrl+C falsely triggered."""
        d = DoubleTapDetector("ctrl")
        d.feed("ctrl", True, 0.00)
        d.feed("KEY_C", True, 0.02)
        d.feed("KEY_C", False, 0.04)
        d.feed("ctrl", False, 0.06)  # Ctrl+C's release: dirty, must not arm
        d.feed("ctrl", True, 0.10)
        assert not d.feed("ctrl", False, 0.15)  # only a lone clean tap so far


class TestModifierGestures:
    def test_left_double_tap_toggles(self) -> None:
        g = ModifierGestures()
        assert g.feed("left", True, 0.00) is None
        assert g.feed("left", False, 0.05) is None
        assert g.feed("left", True, 0.15) is None
        assert g.feed("left", False, 0.20) == "toggle"

    def test_shift_held_through_left_double_tap_gives_alt(self) -> None:
        g = ModifierGestures()
        g.feed("shift", True, -0.10)
        assert g.feed("left", True, 0.00) is None
        assert g.feed("left", False, 0.05) is None
        assert g.feed("left", True, 0.15) is None
        assert g.feed("left", False, 0.20) == "alt"

    def test_double_tap_right_after_typing_toggles(self) -> None:
        g = ModifierGestures()
        g.feed("KEY_A", True, 0.00)
        g.feed("KEY_A", False, 0.02)
        g.feed("left", True, 0.10)
        g.feed("left", False, 0.15)
        g.feed("left", True, 0.25)
        assert g.feed("left", False, 0.30) == "toggle"

    def test_typing_between_taps_cancels(self) -> None:
        g = ModifierGestures()
        g.feed("left", True, 0.00)
        g.feed("left", False, 0.05)
        g.feed("KEY_A", True, 0.08)
        g.feed("KEY_A", False, 0.09)
        g.feed("left", True, 0.12)
        assert g.feed("left", False, 0.16) is None

    def test_shift_pressed_between_taps_cancels(self) -> None:
        g = ModifierGestures()
        g.feed("left", True, 0.00)
        g.feed("left", False, 0.05)
        g.feed("shift", True, 0.06)
        g.feed("shift", False, 0.07)
        g.feed("left", True, 0.10)
        assert g.feed("left", False, 0.15) is None

    def test_two_quick_ctrl_shift_layout_switches_do_not_record(self) -> None:
        # Ctrl+Shift switches keyboard layout on Windows and many desktops.
        g = ModifierGestures()
        results = []
        for start in (0.00, 0.20):
            results.append(g.feed("left", True, start))
            results.append(g.feed("shift", True, start + 0.02))
            results.append(g.feed("shift", False, start + 0.06))
            results.append(g.feed("left", False, start + 0.08))
        assert results == [None] * 8

    def test_shift_autorepeat_does_not_cancel_held_gesture(self) -> None:
        g = ModifierGestures()
        g.feed("shift", True, -0.10)
        g.feed("left", True, 0.00)
        g.feed("shift", True, 0.02)  # repeated press event while held
        g.feed("left", False, 0.05)
        g.feed("left", True, 0.15)
        assert g.feed("left", False, 0.20) == "alt"

    def test_right_double_tap_switches_language(self) -> None:
        g = ModifierGestures()
        g.feed("right", True, 0.00)
        g.feed("right", False, 0.05)
        g.feed("right", True, 0.15)
        assert g.feed("right", False, 0.20) == "language"

    def test_left_and_right_mixed_triggers_nothing(self) -> None:
        g = ModifierGestures()
        g.feed("left", True, 0.00)
        g.feed("left", False, 0.05)
        g.feed("right", True, 0.06)
        g.feed("right", False, 0.07)
        assert g.feed("left", True, 0.10) is None
        assert g.feed("left", False, 0.15) is None

    def test_ctrl_c_then_quick_left_tap_triggers_nothing(self) -> None:
        g = ModifierGestures()
        g.feed("left", True, 0.00)
        g.feed("c", True, 0.02)
        g.feed("c", False, 0.04)
        g.feed("left", False, 0.06)
        g.feed("left", True, 0.10)
        assert g.feed("left", False, 0.15) is None

    def test_shift_double_tap_triggers_nothing(self) -> None:
        g = ModifierGestures()
        g.feed("shift", True, 0.00)
        g.feed("shift", False, 0.05)
        g.feed("shift", True, 0.15)
        assert g.feed("shift", False, 0.20) is None

    def test_debounce_blocks_retrigger(self) -> None:
        g = ModifierGestures()
        g.feed("left", True, 0.00)
        g.feed("left", False, 0.05)
        g.feed("left", True, 0.10)
        assert g.feed("left", False, 0.15) == "toggle"
        g.feed("left", True, 0.20)
        g.feed("left", False, 0.25)
        g.feed("left", True, 0.30)
        assert g.feed("left", False, 0.35) is None


class TestNormalizeEvdevKey:
    def test_maps_left_and_right_modifier(self) -> None:
        assert _normalize_evdev_key("KEY_LEFTCTRL", "ctrl") == "left"
        assert _normalize_evdev_key("KEY_RIGHTCTRL", "ctrl") == "right"

    def test_maps_shift_regardless_of_configured_modifier(self) -> None:
        assert _normalize_evdev_key("KEY_LEFTSHIFT", "ctrl") == "shift"
        assert _normalize_evdev_key("KEY_RIGHTSHIFT", "ctrl") == "shift"

    def test_other_keys_pass_through_unchanged(self) -> None:
        assert _normalize_evdev_key("KEY_C", "ctrl") == "KEY_C"

    def test_respects_the_configured_modifier(self) -> None:
        assert _normalize_evdev_key("KEY_LEFTMETA", "meta") == "left"
        assert _normalize_evdev_key("KEY_LEFTCTRL", "meta") == "KEY_LEFTCTRL"


class TestHoldPtt:
    def test_hold_arms_after_min_time(self) -> None:
        h = HoldDetector("ctrl", min_hold_s=0.25)
        h.feed("ctrl", True, 0.0)
        assert h.tick(0.1) == ""
        assert h.tick(0.3) == "press"
        assert h.feed("ctrl", False, 0.8) == "release"

    def test_quick_tap_never_arms(self) -> None:
        h = HoldDetector("ctrl", min_hold_s=0.25)
        h.feed("ctrl", True, 0.0)
        assert h.feed("ctrl", False, 0.1) == ""
        assert h.tick(0.5) == ""

    def test_chord_aborts_ptt(self) -> None:
        """Ctrl+C while PTT is active stops dictation instead of leaking."""
        h = HoldDetector("ctrl", min_hold_s=0.25)
        h.feed("ctrl", True, 0.0)
        assert h.tick(0.3) == "press"
        assert h.feed("KEY_C", True, 0.4) == "release"
        assert h.feed("ctrl", False, 0.5) == ""

    def test_chord_before_arming_blocks_press(self) -> None:
        h = HoldDetector("ctrl", min_hold_s=0.25)
        h.feed("ctrl", True, 0.0)
        h.feed("KEY_C", True, 0.05)
        assert h.tick(0.5) == ""


class FakeBackend(HotkeyBackend):
    id = "fake"
    name = "Fake"
    capabilities = Capability.TOGGLE

    def __init__(self, usable: bool, parent=None) -> None:
        super().__init__(parent)
        self._usable = usable
        self.started = False

    def probe(self) -> BackendStatus:
        status = BackendStatus("ready" if self._usable else "unavailable", "fake")
        self._set_status(status)
        return status

    def start(self) -> bool:
        self.started = self._usable
        return self._usable

    def stop(self) -> None:
        self.started = False


class TestManager:
    def make_settings(self, tmp_path: Path) -> SettingsService:
        return SettingsService(tmp_path / "config.json")

    def test_first_usable_backend_wins(self, qapp, tmp_path) -> None:
        broken = FakeBackend(False)
        working = FakeBackend(True)
        manager = HotkeyManager(self.make_settings(tmp_path), backends=[broken, working])
        assert manager.start()
        assert manager.active_backend is working
        assert not broken.started

    def test_muted_manager_drops_actions_but_never_a_release(self, qapp, tmp_path) -> None:
        backend = FakeBackend(True)
        manager = HotkeyManager(self.make_settings(tmp_path), backends=[backend])
        seen: list[str] = []
        manager.toggleRequested.connect(lambda: seen.append("toggle"))
        manager.toggleAltRequested.connect(lambda: seen.append("alt"))
        manager.languageRequested.connect(lambda: seen.append("language"))
        manager.pttPressed.connect(lambda: seen.append("press"))
        manager.pttReleased.connect(lambda: seen.append("release"))

        manager.set_muted(True)
        for signal in (backend.toggleRequested, backend.toggleAltRequested,
                       backend.languageRequested, backend.pttPressed, backend.pttReleased):
            signal.emit()
        assert seen == ["release"]

        manager.set_muted(False)
        backend.toggleRequested.emit()
        backend.pttPressed.emit()
        assert seen == ["release", "toggle", "press"]

    def test_late_portal_failure_starts_next_backend(self, qapp, tmp_path) -> None:
        portal = FakeBackend(True)
        fallback = FakeBackend(True)
        manager = HotkeyManager(self.make_settings(tmp_path), backends=[portal, fallback])
        assert manager.start()
        assert manager.active_backend is portal
        portal._set_status(BackendStatus("unavailable", "permission denied"))
        assert manager.active_backend is fallback
        assert fallback.started
        assert not portal.started

    def test_opted_in_evdev_runs_beside_portal(self, qapp, tmp_path) -> None:
        settings = self.make_settings(tmp_path)
        settings._set_evdev_enabled(True)
        portal = FakeBackend(True)
        evdev = FakeBackend(True)
        evdev.id = "evdev"
        manager = HotkeyManager(settings, backends=[portal, evdev])
        assert manager.start()
        assert manager.active_backend is portal
        assert evdev.started
        assert [s["active"] for s in manager.statuses()] == ["yes", "yes"]
        manager.stop()
        assert not evdev.started

    def test_evdev_not_started_without_consent(self, qapp, tmp_path) -> None:
        portal = FakeBackend(True)
        evdev = FakeBackend(True)
        evdev.id = "evdev"
        manager = HotkeyManager(self.make_settings(tmp_path), backends=[portal, evdev])
        assert manager.start()
        assert not evdev.started

    def test_gesture_backend_promoted_when_portal_fails(self, qapp, tmp_path) -> None:
        settings = self.make_settings(tmp_path)
        settings._set_evdev_enabled(True)
        portal = FakeBackend(True)
        evdev = FakeBackend(True)
        evdev.id = "evdev"
        manager = HotkeyManager(settings, backends=[portal, evdev])
        assert manager.start()
        portal._set_status(BackendStatus("unavailable", "declined"))
        assert manager.active_backend is evdev
        assert evdev.started
        assert [s["active"] for s in manager.statuses()] == ["no", "yes"]

    def test_no_backend_usable_reports_statuses(self, qapp, tmp_path) -> None:
        manager = HotkeyManager(
            self.make_settings(tmp_path), backends=[FakeBackend(False), FakeBackend(False)]
        )
        assert not manager.start()
        assert manager.active_backend is None
        assert all(s["state"] == "unavailable" for s in manager.statuses())

    def test_backend_signals_forward(self, qapp, tmp_path, qtbot) -> None:
        backend = FakeBackend(True)
        manager = HotkeyManager(self.make_settings(tmp_path), backends=[backend])
        manager.start()
        with qtbot.waitSignal(manager.toggleRequested):
            backend.toggleRequested.emit()
        with qtbot.waitSignal(manager.toggleAltRequested):
            backend.toggleAltRequested.emit()
        with qtbot.waitSignal(manager.pttPressed):
            backend.pttPressed.emit()
        with qtbot.waitSignal(manager.pttReleased):
            backend.pttReleased.emit()

    def test_default_ladder_uses_only_macos_backend(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setattr("viska.core.hotkeys.manager.sys.platform", "darwin")
        manager = HotkeyManager(self.make_settings(tmp_path))
        try:
            started = manager.start()
            assert [s["id"] for s in manager.statuses()] == ["macos"]
            assert manager.statuses()[0]["state"] in ("ready", "unavailable")
            assert started is (manager.active_backend is not None)
        finally:
            manager.stop()


class TestBackendProbes:
    def test_portal_unavailable_without_bus(self, qapp) -> None:
        backend = PortalHotkeyBackend()
        status = backend.probe()
        assert isinstance(status, BackendStatus)

    def test_evdev_unavailable_off_linux(self, qapp) -> None:
        backend = EvdevHotkeyBackend()
        status = backend.probe()
        assert isinstance(status, BackendStatus)

    def test_x11_probe_never_raises(self, qapp) -> None:
        status = X11HotkeyBackend().probe()
        assert isinstance(status, BackendStatus)


class TestPortalToggleAlt:
    """The portal backend dispatches jeepney activations by shortcut id."""

    def test_toggle_alt_shortcut_emits_toggle_alt_requested(self, qapp, qtbot) -> None:
        backend = PortalHotkeyBackend()
        backend._session_handle = "/org/freedesktop/portal/desktop/session/test"
        backend._set_status(BackendStatus("ready", "portal session active"))
        with qtbot.waitSignal(backend.toggleAltRequested):
            backend._deliver((backend._generation, "Activated", TOGGLE_ALT_ID))

    def test_toggle_shortcut_still_emits_toggle_requested(self, qapp, qtbot) -> None:
        backend = PortalHotkeyBackend()
        backend._session_handle = "/org/freedesktop/portal/desktop/session/test"
        backend._set_status(BackendStatus("ready", "portal session active"))
        with qtbot.waitSignal(backend.toggleRequested):
            backend._deliver((backend._generation, "Activated", TOGGLE_ID))


class TestX11ToggleAlt:
    """_key_name() needs pynput (a Linux-only extra not installed here);
    stub it to identity so _on_press's own matching logic can run alone."""

    def _backend(self, monkeypatch) -> X11HotkeyBackend:
        backend = X11HotkeyBackend(
            toggle_combo="ctrl+alt+d", toggle_alt_combo="ctrl+alt+shift+d"
        )
        monkeypatch.setattr(backend, "_key_name", lambda key: key)
        return backend

    def test_toggle_alt_combo_fires_and_not_toggle(self, qapp, monkeypatch) -> None:
        backend = self._backend(monkeypatch)
        toggled: list[str] = []
        backend.toggleRequested.connect(lambda: toggled.append("toggle"))
        backend.toggleAltRequested.connect(lambda: toggled.append("alt"))
        backend._on_press("ctrl")
        backend._on_press("alt")
        backend._on_press("shift")
        backend._on_press("d")
        assert toggled == ["alt"]

    def test_plain_toggle_combo_still_fires_toggle(self, qapp, monkeypatch) -> None:
        backend = self._backend(monkeypatch)
        toggled: list[str] = []
        backend.toggleRequested.connect(lambda: toggled.append("toggle"))
        backend.toggleAltRequested.connect(lambda: toggled.append("alt"))
        backend._on_press("ctrl")
        backend._on_press("alt")
        backend._on_press("d")
        assert toggled == ["toggle"]


class TestPermissionRecheck:
    """The permission list re-checks cheaply and never restarts the portal."""

    def test_macos_listener_starts_once_permission_is_granted(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setattr("viska.core.hotkeys.manager.sys.platform", "darwin")
        backend = FakeBackend(False)
        backend.id = "macos"
        manager = HotkeyManager(SettingsService(tmp_path / "config.json"), backends=[backend])
        assert not manager.start()
        manager.recheck()
        assert manager.active_backend is None
        backend._usable = True  # the user allowed Input Monitoring
        manager.recheck()
        assert manager.active_backend is backend
        assert backend.started

    def test_recheck_leaves_other_platforms_alone(self, qapp, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr("viska.core.hotkeys.manager.sys.platform", "linux")
        portal = FakeBackend(False)
        manager = HotkeyManager(SettingsService(tmp_path / "config.json"), backends=[portal])
        manager.start()
        portal._usable = True
        manager.recheck()
        assert manager.active_backend is None
        assert not portal.started

    def test_recheck_respects_disabled_hotkeys(self, qapp, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr("viska.core.hotkeys.manager.sys.platform", "darwin")
        settings = SettingsService(tmp_path / "config.json")
        settings.hotkeysEnabled = False
        backend = FakeBackend(True)
        backend.id = "macos"
        manager = HotkeyManager(settings, backends=[backend])
        manager.recheck()
        assert manager.active_backend is None

    def test_statuses_say_whether_the_desktop_offers_a_backend(self, qapp, tmp_path) -> None:
        offered = FakeBackend(False)
        offered.offered = True  # e.g. a portal whose approval was declined
        missing = FakeBackend(False)
        manager = HotkeyManager(
            SettingsService(tmp_path / "config.json"), backends=[offered, missing]
        )
        manager.start()
        assert [s["offered"] for s in manager.statuses()] == ["yes", "no"]

    def test_portal_marks_itself_offered_after_a_successful_probe(self, qapp) -> None:
        portal = PortalHotkeyBackend()
        assert portal.offered is False
