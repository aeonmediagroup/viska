"""macOS global hotkeys through a Quartz listen-only event tap.

Quartz is deliberately imported at runtime: PyObjC is optional and the
backend must remain harmless on non-macOS installations.  Input Monitoring is
required for listen-only taps, so its status and the System Settings remedy
are surfaced through the regular backend-status contract.
"""

from __future__ import annotations

import importlib
import sys
import threading
import time
from contextlib import suppress
from typing import Any

from PySide6.QtCore import QObject

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend
from viska.core.hotkeys.evdev import ModifierGestures

_INPUT_MONITORING_HINT = (
    "Allow Viska in System Settings → Privacy & Security → Input Monitoring, then restart Viska."
)
_PYOBJC_HINT = 'Install PyObjC: pip install "pyobjc-framework-Quartz"'

# CGEventFlags values are stable Quartz ABI constants.  Keeping them here makes
# combo matching testable without importing Quartz on Linux.
_FLAG_SHIFT = 1 << 17
_FLAG_CONTROL = 1 << 18
_FLAG_OPTION = 1 << 19
_FLAG_COMMAND = 1 << 20
_ALL_SHORTCUT_MODIFIER_FLAGS = _FLAG_SHIFT | _FLAG_CONTROL | _FLAG_OPTION | _FLAG_COMMAND

_EVENT_KEY_DOWN = 10
_EVENT_KEY_UP = 11
_EVENT_FLAGS_CHANGED = 12

_MODIFIER_FLAGS = {
    "shift": _FLAG_SHIFT,
    "ctrl": _FLAG_CONTROL,
    "alt": _FLAG_OPTION,
    "cmd": _FLAG_COMMAND,
}
_MODIFIER_ALIASES = {
    "control": "ctrl",
    "option": "alt",
    "command": "cmd",
    "super": "cmd",
}

# Virtual key codes are hardware positions for the standard ANSI keyboard.
# They cover the configurable shortcuts Viska exposes without depending on a
# keyboard-layout-sensitive character conversion API inside the event callback.
_KEY_CODES = {
    "a": 0,
    "s": 1,
    "d": 2,
    "f": 3,
    "h": 4,
    "g": 5,
    "z": 6,
    "x": 7,
    "c": 8,
    "v": 9,
    "b": 11,
    "q": 12,
    "w": 13,
    "e": 14,
    "r": 15,
    "y": 16,
    "t": 17,
    "1": 18,
    "2": 19,
    "3": 20,
    "4": 21,
    "6": 22,
    "5": 23,
    "9": 25,
    "7": 26,
    "8": 28,
    "0": 29,
    "o": 31,
    "u": 32,
    "i": 34,
    "p": 35,
    "l": 37,
    "j": 38,
    "k": 40,
    "n": 45,
    "m": 46,
    "space": 49,
    "tab": 48,
    "return": 36,
    "enter": 36,
    "escape": 53,
    "esc": 53,
    "left": 123,
    "right": 124,
    "down": 125,
    "up": 126,
    "f1": 122,
    "f2": 120,
    "f3": 99,
    "f4": 118,
    "f5": 96,
    "f6": 97,
    "f7": 98,
    "f8": 100,
    "f9": 101,
    "f10": 109,
    "f11": 103,
    "f12": 111,
    "f13": 105,
    "f14": 107,
    "f15": 113,
    "f16": 106,
    "f17": 64,
    "f18": 79,
    "f19": 80,
    "f20": 90,
}
_FUNCTION_KEYS = {f"f{n}" for n in range(1, 21)}
# kVK_Command is the left Command key.  On a PC keyboard attached to a Mac,
# macOS maps the Windows/Meta key at this position to Command as well.
_LEFT_COMMAND_KEY_CODES = {55}
# kVK_RightCommand: its own double-tap now switches the dictation language.
_RIGHT_COMMAND_KEY_CODES = {54}
_COMMAND_KEY_CODES = _LEFT_COMMAND_KEY_CODES | _RIGHT_COMMAND_KEY_CODES
# kVK_Shift / kVK_RightShift: held through a left-Command double-tap, either
# one selects "alt" (record with the opposite proofread choice) instead of
# cancelling the gesture.
_SHIFT_KEY_CODES = {56, 60}
# Control and Option must still invalidate a double-tap in progress; Command
# and Shift are handled on their own dedicated paths above.
_NON_ALT_SHORTCUT_MODIFIER_FLAGS = _FLAG_CONTROL | _FLAG_OPTION


def _load_quartz() -> Any:
    """Load PyObjC's Quartz bridge only when this backend is actually used."""
    return importlib.import_module("Quartz")


def _parse_fallback_combo(combo: str) -> tuple[int, int] | None:
    """Return (required_flags, keycode), or None for an unsupported combo."""
    parts = [part.strip().lower() for part in combo.split("+") if part.strip()]
    if not parts:
        return None
    flags = 0
    keys: list[str] = []
    for part in parts:
        normalized = _MODIFIER_ALIASES.get(part, part)
        if normalized in _MODIFIER_FLAGS:
            flags |= _MODIFIER_FLAGS[normalized]
        else:
            keys.append(normalized)
    # A lone function key is allowed; anything else needs a modifier.
    if len(keys) != 1 or (not flags and keys[0] not in _FUNCTION_KEYS):
        return None
    keycode = _KEY_CODES.get(keys[0])
    return (flags, keycode) if keycode is not None else None


class _MacOSGestureDetector:
    """Pure Quartz-event interpretation for the double-Command gestures
    (left → toggle/alt, right → language) plus the toggle fallback combo.

    Translates FlagsChanged/KeyDown into ModifierGestures's normalized
    "left"/"right"/"shift"/foreign keys, keeping the chord-purity
    protections a shared CGEventFlags bit needs: Command and Shift are each
    shared between their left/right physical keys, so a key's own press vs.
    release has to be inferred from whether it was already tracked as down.
    """

    def __init__(self, fallback_combo: str, double_tap_enabled: bool = True) -> None:
        self._gestures = ModifierGestures()
        self._double_tap_enabled = double_tap_enabled
        self._fallback = _parse_fallback_combo(fallback_combo)
        self._fallback_down = False
        self._command_keys_down: set[int] = set()  # subset of _COMMAND_KEY_CODES
        self._shift_keys_down: set[int] = set()  # subset of _SHIFT_KEY_CODES

    def feed(self, event_type: int, keycode: int, flags: int, now: float) -> str | None:
        """Return "toggle"/"alt"/"language" for one gesture, or None."""
        if event_type == _EVENT_FLAGS_CHANGED:
            result = self._feed_flags_changed(keycode, flags, now)
        elif event_type == _EVENT_KEY_DOWN:
            # Regular keyDown is the purity check: Command/Shift+key cannot
            # become a clean double-tap gesture. Modifier keys use
            # FlagsChanged and are handled above.
            result = (
                self._gestures.feed(f"key{keycode}", True, now)
                if self._double_tap_enabled
                else None
            )
        else:
            result = None
        return self._feed_fallback(event_type, keycode, flags) or result

    def _feed_flags_changed(self, keycode: int, flags: int, now: float) -> str | None:
        if keycode in _COMMAND_KEY_CODES:
            # A Command chord (the other Command key, or Control/Option) must
            # never become a bare double-tap — recheck on every event so the
            # taint persists for as long as the other modifier stays down.
            other_command_down = bool(self._command_keys_down - {keycode})
            if self._double_tap_enabled and (
                other_command_down or flags & _NON_ALT_SHORTCUT_MODIFIER_FLAGS
            ):
                self._gestures.feed("foreign", True, now)
            pressed = self._transition(self._command_keys_down, keycode, _FLAG_COMMAND, flags)
            if pressed is None or not self._double_tap_enabled:
                return None
            side = "left" if keycode in _LEFT_COMMAND_KEY_CODES else "right"
            return self._gestures.feed(side, pressed, now)
        if keycode in _SHIFT_KEY_CODES:
            pressed = self._transition(self._shift_keys_down, keycode, _FLAG_SHIFT, flags)
            if pressed is None or not self._double_tap_enabled:
                return None
            return self._gestures.feed("shift", pressed, now)
        # Any other modifier (Control, Option, Caps Lock, Fn, …) is foreign to
        # both gestures, on press or release: it can only ever break a chord.
        if self._double_tap_enabled:
            self._gestures.feed("foreign", True, now)
        return None

    def _feed_fallback(self, event_type: int, keycode: int, flags: int) -> str | None:
        if self._fallback is None or keycode != self._fallback[1]:
            return None
        if event_type == _EVENT_KEY_UP:
            self._fallback_down = False
            return None
        if (
            event_type == _EVENT_KEY_DOWN
            and not self._fallback_down
            # Shortcut modifiers must match exactly: cmd+shift+d does not
            # trigger while Control or Option is also held.
            and flags & _ALL_SHORTCUT_MODIFIER_FLAGS == self._fallback[0]
        ):
            self._fallback_down = True
            return "toggle"
        return None

    @staticmethod
    def _transition(tracking: set[int], keycode: int, flag: int, flags: int) -> bool | None:
        """Derive one physical key's press/release from a shared CGEventFlags
        bit (Command and Shift each share one bit between their two keys)."""
        if flags & flag:
            if keycode not in tracking:
                tracking.add(keycode)
                return True
            # The shared flag bit can remain set if the other physical key
            # (left/right) is still held, so a repeated keycode here is a
            # release, not a second press.
            tracking.discard(keycode)
            return False
        if keycode in tracking:
            tracking.discard(keycode)
            return False
        return None


class _MacOSComboDetector:
    """One exact, non-repeating key chord alongside the double-tap listener."""

    def __init__(self, combo: str) -> None:
        self._combo = _parse_fallback_combo(combo)
        self._down = False

    def feed(self, event_type: int, keycode: int, flags: int) -> bool:
        if self._combo is None or keycode != self._combo[1]:
            return False
        if event_type == _EVENT_KEY_UP:
            self._down = False
            return False
        if event_type != _EVENT_KEY_DOWN or self._down:
            return False
        if flags & _ALL_SHORTCUT_MODIFIER_FLAGS != self._combo[0]:
            return False
        self._down = True
        return True


class MacOSHotkeyBackend(HotkeyBackend):
    """Double-Command gestures plus two configurable combos in one event tap."""

    id = "macos"
    name = "macOS (Quartz)"
    capabilities = Capability.TOGGLE | Capability.DOUBLE_TAP

    def __init__(
        self,
        fallback_combo: str = "cmd+shift+d",
        double_tap_enabled: bool = True,
        alt_combo: str = "cmd+alt+shift+d",
        language_combo: str = "ctrl+alt+shift+l",
        translate_combo: str = "",
        command_combo: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._fallback_combo = fallback_combo
        self._double_tap_enabled = double_tap_enabled
        self._alt_combo = alt_combo
        self._language_combo = language_combo
        self._translate_combo = translate_combo
        self._command_combo = command_combo
        self._detector = _MacOSGestureDetector(fallback_combo, double_tap_enabled)
        self._alt_detector = _MacOSComboDetector(alt_combo)
        self._language_detector = _MacOSComboDetector(language_combo)
        self._translate_detector = _MacOSComboDetector(translate_combo)
        self._command_detector = _MacOSComboDetector(command_combo)
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_loop: Any = None
        self._tap: Any = None
        self._startup_ok = False

    def probe(self) -> BackendStatus:
        """Check macOS, optional PyObjC and Input Monitoring without raising."""
        if sys.platform != "darwin":
            status = BackendStatus("unavailable", "macOS-only backend")
        elif _parse_fallback_combo(self._fallback_combo) is None:
            status = BackendStatus(
                "unavailable",
                f"unsupported fallback combo: {self._fallback_combo}",
                "Use one key with modifiers, for example cmd+shift+d.",
            )
        elif _parse_fallback_combo(self._alt_combo) is None:
            status = BackendStatus(
                "unavailable", f"unsupported alt combo: {self._alt_combo}"
            )
        elif self._translate_combo.strip() and _parse_fallback_combo(self._translate_combo) is None:
            status = BackendStatus(
                "unavailable", f"unsupported translate combo: {self._translate_combo}"
            )
        elif self._command_combo.strip() and _parse_fallback_combo(self._command_combo) is None:
            status = BackendStatus(
                "unavailable", f"unsupported command combo: {self._command_combo}"
            )
        elif _parse_fallback_combo(self._language_combo) is None:
            status = BackendStatus(
                "unavailable", f"unsupported language combo: {self._language_combo}"
            )
        else:
            try:
                quartz = _load_quartz()
                preflight = getattr(quartz, "CGPreflightListenEventAccess", None)
                if preflight is None:
                    status = BackendStatus(
                        "unavailable",
                        "Quartz lacks Input Monitoring support",
                        _PYOBJC_HINT,
                    )
                elif not preflight():
                    status = BackendStatus(
                        "unavailable",
                        "Input Monitoring permission is not granted",
                        _INPUT_MONITORING_HINT,
                    )
                else:
                    status = BackendStatus("ready", "Quartz listen-only event tap")
            except Exception as exc:
                status = BackendStatus(
                    "unavailable", f"Quartz/PyObjC unavailable: {exc}", _PYOBJC_HINT
                )
        self._set_status(status)
        return status

    def request_input_monitoring_access(self) -> BackendStatus:
        """Ask macOS for Input Monitoring access when Quartz exposes the request API."""
        if sys.platform != "darwin":
            return self.probe()
        try:
            request = getattr(_load_quartz(), "CGRequestListenEventAccess", None)
            if request is None:
                self._set_status(
                    BackendStatus(
                        "unavailable",
                        "Quartz cannot request Input Monitoring access",
                        _INPUT_MONITORING_HINT,
                    )
                )
                return self.status
            request()
        except Exception as exc:
            self._set_status(
                BackendStatus(
                    "unavailable", f"Input Monitoring request failed: {exc}", _INPUT_MONITORING_HINT
                )
            )
            return self.status
        return self.probe()

    # Short alias for settings code that labels this action simply "Request access".
    request_access = request_input_monitoring_access

    def start(self) -> bool:
        """Create the event tap on its own CFRunLoop; failures stay status-only."""
        try:
            if self._thread is not None and self._thread.is_alive():
                return True
            if not self.probe().usable:
                return False
            self._stop_event.clear()
            self._ready_event.clear()
            self._startup_ok = False
            self._detector = _MacOSGestureDetector(
                self._fallback_combo, self._double_tap_enabled
            )
            self._alt_detector = _MacOSComboDetector(self._alt_combo)
            self._language_detector = _MacOSComboDetector(self._language_combo)
            self._translate_detector = _MacOSComboDetector(self._translate_combo)
            self._command_detector = _MacOSComboDetector(self._command_combo)
            self._thread = threading.Thread(
                target=self._run_event_loop,
                name="viska-macos-hotkeys",
                daemon=True,
            )
            self._thread.start()
            if self._ready_event.wait(timeout=1.0) and self._startup_ok:
                return True
            self.stop()
            if self.status.usable:
                self._set_status(BackendStatus("unavailable", "Quartz event tap did not start"))
            return False
        except Exception as exc:
            self._set_status(BackendStatus("unavailable", f"Quartz event tap failed: {exc}"))
            return False

    def stop(self) -> None:
        """Stop safely from any thread; repeating stop() is harmless."""
        self._stop_event.set()
        run_loop = self._run_loop
        if run_loop is not None:
            with suppress(Exception):
                quartz = _load_quartz()
                quartz.CFRunLoopStop(run_loop)
                quartz.CFRunLoopWakeUp(run_loop)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if thread is not None and not thread.is_alive():
            self._thread = None

    def _handle_key_event(self, event_type: int, keycode: int, flags: int, now: float) -> None:
        """Emit the matching signal after pure gesture interpretation; exposed for unit tests."""
        gesture = self._detector.feed(event_type, keycode, flags, now)
        if gesture == "toggle":
            self.toggleRequested.emit()
        elif gesture == "alt":
            self.toggleAltRequested.emit()
        elif gesture == "language":
            self.languageRequested.emit()
        if self._alt_detector.feed(event_type, keycode, flags):
            self.toggleAltRequested.emit()
        if self._language_detector.feed(event_type, keycode, flags):
            self.languageRequested.emit()
        if self._translate_detector.feed(event_type, keycode, flags):
            self.translateRequested.emit()
        if self._command_detector.feed(event_type, keycode, flags):
            self.commandRequested.emit()

    # -- Quartz callback and its dedicated CFRunLoop ----------------------

    def _event_callback(
        self, quartz: Any, _proxy: Any, event_type: int, event: Any, _refcon: Any
    ) -> Any:  # pragma: no cover - exercised through macOS Quartz
        try:
            disabled_types = {
                getattr(quartz, "kCGEventTapDisabledByTimeout", -1),
                getattr(quartz, "kCGEventTapDisabledByUserInput", -2),
            }
            if event_type in disabled_types:
                # Key-up events may have been lost while the tap was disabled.
                # Neither a half-finished double tap nor a held fallback key
                # may survive recovery.
                self._detector = _MacOSGestureDetector(
                    self._fallback_combo, self._double_tap_enabled
                )
                self._alt_detector = _MacOSComboDetector(self._alt_combo)
                self._language_detector = _MacOSComboDetector(self._language_combo)
                self._translate_detector = _MacOSComboDetector(self._translate_combo)
                self._command_detector = _MacOSComboDetector(self._command_combo)
                if not self._stop_event.is_set() and self._tap is not None:
                    try:
                        quartz.CGEventTapEnable(self._tap, True)
                        is_enabled = getattr(quartz, "CGEventTapIsEnabled", None)
                        if is_enabled is not None and not is_enabled(self._tap):
                            raise RuntimeError(self.tr("macOS did not re-enable the event tap"))
                        self._set_status(BackendStatus("ready", "Quartz listen-only event tap"))
                    except Exception as exc:
                        self._set_status(BackendStatus(
                            "unavailable", f"Quartz event tap failed: {exc}", _INPUT_MONITORING_HINT
                        ))
                return event
            if event_type not in (
                quartz.kCGEventKeyDown,
                quartz.kCGEventKeyUp,
                quartz.kCGEventFlagsChanged,
            ):
                return event
            keycode = quartz.CGEventGetIntegerValueField(event, quartz.kCGKeyboardEventKeycode)
            flags = quartz.CGEventGetFlags(event)
            self._handle_key_event(event_type, keycode, flags, time.monotonic())
        except Exception:
            # A callback exception must never tear down macOS's event-tap thread.
            pass
        return event

    def _run_event_loop(self) -> None:  # pragma: no cover - exercised on macOS
        source: Any = None
        quartz: Any = None
        run_loop: Any = None
        tap: Any = None
        try:
            quartz = _load_quartz()
            event_mask = (
                quartz.CGEventMaskBit(quartz.kCGEventKeyDown)
                | quartz.CGEventMaskBit(quartz.kCGEventKeyUp)
                | quartz.CGEventMaskBit(quartz.kCGEventFlagsChanged)
            )
            tap = quartz.CGEventTapCreate(
                quartz.kCGSessionEventTap,
                quartz.kCGHeadInsertEventTap,
                quartz.kCGEventTapOptionListenOnly,
                event_mask,
                lambda proxy, event_type, event, refcon: self._event_callback(
                    quartz, proxy, event_type, event, refcon
                ),
                None,
            )
            if tap is None:
                raise RuntimeError("macOS rejected the listen-only event tap")
            source = quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            if source is None:
                raise RuntimeError("could not create Quartz run-loop source")
            run_loop = quartz.CFRunLoopGetCurrent()
            self._tap = tap
            self._run_loop = run_loop
            quartz.CFRunLoopAddSource(run_loop, source, quartz.kCFRunLoopCommonModes)
            quartz.CGEventTapEnable(tap, True)
            self._startup_ok = True
            self._ready_event.set()
            if not self._stop_event.is_set():
                quartz.CFRunLoopRun()
        except Exception as exc:
            self._set_status(
                BackendStatus(
                    "unavailable", f"Quartz event tap failed: {exc}", _INPUT_MONITORING_HINT
                )
            )
        finally:
            self._ready_event.set()
            if quartz is not None and run_loop is not None and source is not None:
                with suppress(Exception):
                    quartz.CFRunLoopRemoveSource(run_loop, source, quartz.kCFRunLoopCommonModes)
            if quartz is not None and tap is not None:
                with suppress(Exception):
                    quartz.CFMachPortInvalidate(tap)
            if self._run_loop is run_loop:
                self._run_loop = None
            if self._tap is tap:
                self._tap = None
            if self._thread is threading.current_thread():
                self._thread = None
