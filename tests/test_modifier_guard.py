"""Linux: wait for held modifiers before wtype/ydotool/xdotool deliver text."""

import sys
import time
import types

import pytest

from viska.core.inject import modifier_guard
from viska.core.inject.backends import WtypeBackend, XdotoolBackend, YdotoolBackend

KEY_LEFTCTRL = 29
KEY_A = 30


class FakeDevice:
    def __init__(self, held_until: float | None, keys=(KEY_LEFTCTRL,)) -> None:
        # held_until: monotonic time the keys are released; None = never.
        self.held_until = held_until
        self.keys = list(keys)
        self.closed = False
        self.polls = 0

    def active_keys(self):
        self.polls += 1
        if self.held_until is not None and time.monotonic() >= self.held_until:
            return []
        return self.keys

    def close(self) -> None:
        self.closed = True


def install_fake_evdev(monkeypatch, devices: list) -> None:
    fake = types.ModuleType("evdev")
    paths = [f"/dev/input/event{i}" for i in range(len(devices))]
    fake.list_devices = lambda: list(paths)  # type: ignore[attr-defined]

    def open_device(path):
        device = devices[paths.index(path)]
        if isinstance(device, Exception):
            raise device
        return device

    fake.InputDevice = open_device  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "evdev", fake)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(modifier_guard, "_consented", True)


def test_waits_until_ctrl_is_released(monkeypatch) -> None:
    device = FakeDevice(held_until=time.monotonic() + 0.06)
    install_fake_evdev(monkeypatch, [device])
    started = time.monotonic()
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True
    elapsed = time.monotonic() - started
    assert 0.05 <= elapsed < 0.5
    assert device.polls >= 2
    assert device.closed


def test_gives_up_after_timeout(monkeypatch) -> None:
    device = FakeDevice(held_until=None)
    install_fake_evdev(monkeypatch, [device])
    started = time.monotonic()
    assert modifier_guard.wait_for_modifiers_released(timeout=0.15) is False
    elapsed = time.monotonic() - started
    assert 0.15 <= elapsed < 0.6
    assert device.closed


def test_ordinary_key_held_does_not_wait(monkeypatch) -> None:
    install_fake_evdev(monkeypatch, [FakeDevice(held_until=None, keys=(KEY_A,))])
    started = time.monotonic()
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True
    assert time.monotonic() - started < 0.05


def test_no_read_access_returns_immediately(monkeypatch) -> None:
    install_fake_evdev(monkeypatch, [PermissionError("denied"), PermissionError("denied")])
    started = time.monotonic()
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True
    assert time.monotonic() - started < 0.05


def test_no_devices_listed_returns_immediately(monkeypatch) -> None:
    install_fake_evdev(monkeypatch, [])
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True


def test_without_evdev_returns_immediately(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "evdev", None)  # import raises ImportError
    monkeypatch.setattr(sys, "platform", "linux")
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True


def test_without_consent_the_keyboard_is_never_read(monkeypatch) -> None:
    device = FakeDevice(held_until=None)
    install_fake_evdev(monkeypatch, [device])
    modifier_guard.set_consented(False)
    started = time.monotonic()
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True
    assert time.monotonic() - started < 0.05
    assert device.polls == 0


def test_consent_follows_the_setting(monkeypatch) -> None:
    device = FakeDevice(held_until=None)
    install_fake_evdev(monkeypatch, [device])
    modifier_guard.set_consented(False)
    modifier_guard.set_consented(True)
    assert modifier_guard.wait_for_modifiers_released(timeout=0.05) is False
    assert device.polls >= 1


def test_other_platforms_never_touch_evdev(monkeypatch) -> None:
    install_fake_evdev(monkeypatch, [FakeDevice(held_until=None)])
    monkeypatch.setattr(sys, "platform", "darwin")
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True


def test_device_error_mid_wait_does_not_raise(monkeypatch) -> None:
    class Broken(FakeDevice):
        def active_keys(self):
            raise OSError("unplugged")

    install_fake_evdev(monkeypatch, [Broken(held_until=None)])
    assert modifier_guard.wait_for_modifiers_released(timeout=1.0) is True


@pytest.mark.parametrize(
    ("backend", "text"),
    [(YdotoolBackend(), "x"), (WtypeBackend(), "hej"), (WtypeBackend(), "a\nb"),
     (XdotoolBackend(), "hej"), (XdotoolBackend(), "a\nb")],
)
def test_linux_backends_wait_before_delivery(monkeypatch, backend, text) -> None:
    order: list[str] = []
    monkeypatch.setattr(
        modifier_guard, "wait_for_modifiers_released",
        lambda timeout=1.0: order.append("guard") or False,  # timed out: still delivers
    )
    monkeypatch.setattr(
        "viska.core.inject.backends._run", lambda cmd: order.append("run") or True
    )
    assert backend.inject_prepared(text) is True
    assert order == ["guard", "run"]
