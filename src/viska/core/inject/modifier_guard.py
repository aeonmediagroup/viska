"""Wait for held modifier keys before synthetic typing or pasting (Linux).

If the user still holds Ctrl/Alt/Super/Shift when wtype, ydotool or
xdotool emits text (for example right after a hold-to-talk chord), the
target application reads the text as shortcuts. When the user has given
the evdev consent (``evdev_enabled``, the same opt-in as the double-tap
hotkey) and devices under ``/dev/input`` can be opened, this polls the
kernel key state (EVIOCGKEY via ``InputDevice.active_keys()``) until no
modifier is down or the timeout passes.

Reading the keyboard is never done without that consent: being in the
``input`` group is not enough. Without consent, without access, without
evdev, or on other platforms it returns at once.

It never raises and never stops delivery: after the timeout the caller
types anyway. ``evdev`` is imported lazily so the module imports
everywhere.
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time
from typing import Any

log = logging.getLogger(__name__)

POLL_INTERVAL_S = 0.02

# linux/input-event-codes.h: KEY_LEFTCTRL, KEY_RIGHTCTRL, KEY_LEFTSHIFT,
# KEY_RIGHTSHIFT, KEY_LEFTALT, KEY_RIGHTALT, KEY_LEFTMETA, KEY_RIGHTMETA.
MODIFIER_KEY_CODES = frozenset({29, 97, 42, 54, 56, 100, 125, 126})

_consented = False


def set_consented(consented: bool) -> None:
    """Follow the evdev consent setting; the guard is inert until it is on."""
    global _consented
    _consented = bool(consented)


def _open_devices(evdev: Any) -> list[Any]:
    devices = []
    for path in evdev.list_devices():
        try:
            devices.append(evdev.InputDevice(path))
        except Exception:
            continue  # unreadable or vanished device: skip it
    return devices


def _modifier_held(devices: list[Any]) -> bool:
    for device in devices:
        try:
            if MODIFIER_KEY_CODES.intersection(device.active_keys()):
                return True
        except Exception:
            continue  # a device unplugged mid-wait must not block delivery
    return False


def wait_for_modifiers_released(timeout: float = 1.0) -> bool:
    """Block until no modifier is held; True if released (or not checkable).

    Returns False only when a modifier was still down after *timeout*
    seconds. Call from the thread that performs the injection.
    """
    if not _consented or not sys.platform.startswith("linux"):
        return True
    try:
        import evdev
    except Exception:
        return True
    devices: list[Any] = []
    try:
        devices = _open_devices(evdev)
        if not devices:
            return True  # no read access to /dev/input: nothing to wait for
        deadline = time.monotonic() + max(0.0, timeout)
        while _modifier_held(devices):
            if time.monotonic() >= deadline:
                log.info("modifier keys still held after %.2fs; delivering anyway", timeout)
                return False
            time.sleep(POLL_INTERVAL_S)
        return True
    except Exception as exc:
        log.debug("modifier guard skipped: %s", exc)
        return True
    finally:
        for device in devices:
            with contextlib.suppress(Exception):
                device.close()
