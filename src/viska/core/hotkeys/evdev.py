"""Raw evdev backend (opt-in): double-tap modifier and bare-modifier PTT.

These gestures are inexpressible in the portal spec, so this backend
reads /dev/input directly. That requires membership in the `input`
group — keylogging-equivalent capability — and therefore sits behind an
explicit consent screen that says so plainly (CLAUDE.md rule).

The detectors are pure logic (unit-tested everywhere); only the reader
thread is Linux-only. Fixes over VocaLinux: a purity check (any other
key between the taps aborts — Ctrl+C,Ctrl+V no longer false-triggers)
and device hotplug rescan.
"""

from __future__ import annotations

import sys
import threading
from typing import Any

from PySide6.QtCore import QObject

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend


def _sync_devices(devices, list_fn, open_fn, close_fn) -> None:  # noqa: ANN001
    """Open only NEW device paths; close vanished ones. Pure bookkeeping,
    unit-tested — the fd-leaking version of this crashed the app."""
    current = set(list_fn())
    for path in current - set(devices):
        dev = open_fn(path)
        if dev is not None:
            devices[path] = dev
    for path in set(devices) - current:
        close_fn(path)


DOUBLE_TAP_WINDOW_S = 0.3  # second press within this gap
DEBOUNCE_S = 0.5  # ignore re-triggers for this long
HOLD_PTT_MIN_S = 0.25  # bare-modifier hold longer than this = PTT


class DoubleTapDetector:
    """Two clean taps of the same modifier within the window → trigger.

    Purity check: any *other* key pressed between the taps aborts the
    sequence. A debounce stops accidental triple-taps from re-firing.
    """

    def __init__(
        self,
        modifier: str,
        window_s: float = DOUBLE_TAP_WINDOW_S,
        debounce_s: float = DEBOUNCE_S,
    ) -> None:
        self._modifier = modifier
        self._window = window_s
        self._debounce = debounce_s
        self._last_tap_at: float | None = None
        self._dirty = False  # a foreign key intruded since the first tap
        self._modifier_down = False
        self._last_trigger_at = -1e9

    def feed(self, key: str, pressed: bool, now: float) -> bool:
        """Feed one key event; True when a clean double-tap completed."""
        if key != self._modifier:
            if pressed:
                self._dirty = True
            return False
        if pressed:
            self._modifier_down = True
            return False
        # Modifier released = one tap completed.
        self._modifier_down = False
        tap_at = now
        triggered = False
        if (
            self._last_tap_at is not None
            and not self._dirty
            and tap_at - self._last_tap_at <= self._window
            and tap_at - self._last_trigger_at >= self._debounce
        ):
            triggered = True
            self._last_trigger_at = tap_at
            self._last_tap_at = None
        else:
            self._last_tap_at = tap_at
        self._dirty = False
        return triggered


class HoldDetector:
    """Bare-modifier hold: press → (no other key) → release after min_hold.

    Emits press/release verdicts for push-to-talk. Any other key while
    the modifier is down turns the gesture into a normal shortcut chord
    and aborts the PTT.
    """

    def __init__(self, modifier: str, min_hold_s: float = HOLD_PTT_MIN_S) -> None:
        self._modifier = modifier
        self._min_hold = min_hold_s
        self._down_at: float | None = None
        self._dirty = False
        self.active = False

    def feed(self, key: str, pressed: bool, now: float) -> str:
        """Returns "press", "release" or ""."""
        if key != self._modifier:
            if pressed and self._down_at is not None:
                self._dirty = True
                if self.active:
                    self.active = False
                    return "release"  # chord started mid-PTT: stop cleanly
            return ""
        if pressed:
            self._down_at = now
            self._dirty = False
            return ""
        # released
        was_active = self.active
        self._down_at = None
        if was_active:
            self.active = False
            return "release"
        return ""

    def tick(self, now: float) -> str:
        """Call periodically while keys are down; arms PTT after min_hold."""
        if (
            not self.active
            and not self._dirty
            and self._down_at is not None
            and now - self._down_at >= self._min_hold
        ):
            self.active = True
            return "press"
        return ""


class EvdevHotkeyBackend(HotkeyBackend):
    """Double-tap only. The bare-modifier HoldDetector is deliberately NOT
    wired in: it listened on the same modifier, so a slowish single press
    armed PTT and its release stopped the recording (field feedback:
    "single tap stops it"). Double-tap starts, double-tap stops — focus-
    independent, including over Viska's own window."""

    id = "evdev"
    name = "evdev (raw input)"
    capabilities = Capability.DOUBLE_TAP

    def __init__(self, modifier: str = "ctrl", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._modifier = modifier
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def probe(self) -> BackendStatus:
        if sys.platform != "linux":
            status = BackendStatus("unavailable", "evdev is Linux-only")
        else:
            try:
                import evdev

                devices = [
                    d for d in (evdev.InputDevice(p) for p in evdev.list_devices())
                    if "EV_KEY" in str(d.capabilities(verbose=True))
                ]
                if devices:
                    status = BackendStatus("ready", f"{len(devices)} keyboard device(s)")
                else:
                    status = BackendStatus(
                        "unavailable",
                        "no readable input devices",
                        "Join the input group: sudo usermod -aG input $USER, then "
                        "re-login (or run `sg input viska` to try without re-login).",
                    )
            except PermissionError:
                status = BackendStatus(
                    "unavailable",
                    "permission denied on /dev/input",
                    "Join the input group: sudo usermod -aG input $USER, then re-login.",
                )
            except Exception as exc:
                status = BackendStatus(
                    "unavailable",
                    f"evdev not importable: {exc}",
                    'Install the Linux extra: pip install "viska[linux]"',
                )
        self._set_status(status)
        return status

    def start(self) -> bool:
        if not self.probe().usable:
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._read_loop, name="viska-evdev", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._thread = None

    # -- Linux-only reader thread -----------------------------------------

    def _modifier_keycodes(self) -> set[str]:
        base = self._modifier.upper()
        return {f"KEY_LEFT{base}", f"KEY_RIGHT{base}"}

    def _read_loop(self) -> None:  # pragma: no cover — exercised on the VM
        import contextlib
        import select
        import time

        import evdev

        double_tap = DoubleTapDetector("mod")
        mod_codes = self._modifier_keycodes()

        # Keyed by device PATH, never by fd: the old fd-keyed rescan
        # re-opened every device each pass (fds are always new numbers)
        # and leaked descriptors until pipe2() failed and the whole
        # process aborted in EGL (field coredump on KDE Wayland/NVIDIA).
        devices: dict[str, Any] = {}

        def open_device(path: str) -> Any | None:
            try:
                dev = evdev.InputDevice(path)
                if evdev.ecodes.EV_KEY in dev.capabilities():
                    return dev
                dev.close()
            except OSError:
                pass
            return None

        def close_device(path: str) -> None:
            dev = devices.pop(path, None)
            if dev is not None:
                with contextlib.suppress(OSError):
                    dev.close()

        _sync_devices(devices, evdev.list_devices, open_device, close_device)
        last_rescan = time.monotonic()
        while not self._stop_event.is_set():
            fd_map = {dev.fd: path for path, dev in devices.items()}
            if fd_map:
                ready, _, _ = select.select(list(fd_map), [], [], 0.05)
            else:
                time.sleep(0.2)
                ready = []
            now = time.monotonic()
            for fd in ready:
                path = fd_map[fd]
                try:
                    for event in devices[path].read():
                        if event.type != evdev.ecodes.EV_KEY or event.value == 2:
                            continue  # 2 = autorepeat
                        names = evdev.ecodes.KEY.get(event.code, "")
                        name = names[0] if isinstance(names, (list, tuple)) else names
                        key = "mod" if name in mod_codes else name
                        pressed = event.value == 1
                        if double_tap.feed(key, pressed, now):
                            self.toggleRequested.emit()
                except OSError:
                    # SYN_DROPPED storms / unplugged device → drop (and close).
                    close_device(path)
            if now - last_rescan > 2.0:  # hotplug + resume rescan
                last_rescan = now
                _sync_devices(devices, evdev.list_devices, open_device, close_device)
        for path in list(devices):
            close_device(path)
