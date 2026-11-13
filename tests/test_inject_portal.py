"""RemoteDesktop consent, ladder status and ydotool setup regression tests."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import viska.core.inject.backends as backends
import viska.core.inject.portal as portal
import viska.core.inject.setup as setup
from viska.core.inject.base import InjectionLadder
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus

REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeFilter:
    def __init__(self, rule, queue):
        self.rule = rule
        self.queue = queue

    def close(self):
        pass


class FakeProxy:
    def AddMatch(self, rule):
        pass

    def RemoveMatch(self, rule):
        pass


class FakeBus:
    unique_name = ":1.70"

    def __init__(self):
        self.calls = []
        self.signals = []
        self.bus_proxy = FakeProxy()
        self.pending = None
        self.version = 2
        self.devices = 7
        self.declined = False
        self.reject: set[str] = set()

    def filter(self, rule, *, queue):
        self.pending = FakeFilter(rule, queue)
        return self.pending

    def recv_until_filtered(self, queue, *, timeout):
        del timeout
        if queue:
            return queue.popleft()
        raise TimeoutError

    def recv_messages(self, *, timeout):
        del timeout
        if self.signals and self.pending:
            self.pending.queue.append(self.signals.pop(0))
            return
        raise TimeoutError

    def send_and_get_reply(self, msg, *, timeout):
        del timeout
        from jeepney import DBusAddress, new_method_return, new_signal

        method = msg.header.fields.get(__import__("jeepney").HeaderFields.member)
        self.calls.append((method, msg.header.fields, msg.body))
        if method == "Get":
            value = self.version if msg.body[1] == "version" else self.devices
            return new_method_return(msg, "v", (("u", value),))
        if method in self.reject:
            from jeepney.low_level import Header, Message, MessageType

            error = Message(
                Header(msg.header.endianness, MessageType.error, 0, 0, 0,
                       {__import__("jeepney").HeaderFields.error_name:
                        "org.freedesktop.DBus.Error.NotSupported"}),
                (),
            )
            from jeepney.wrappers import DBusErrorResponse

            raise DBusErrorResponse(error)
        if method in ("CreateSession", "SelectDevices", "Start"):
            token = msg.body[-1]["handle_token"][1]
            path = f"{portal.PATH}/request/1_70/{token}"
            data = (
                {"session_handle": ("o", f"{portal.PATH}/session/1_70/s")}
                if method == "CreateSession"
                else (
                    {"devices": ("u", 1), "restore_token": ("s", "second")}
                    if method == "Start"
                    else {}
                )
            )
            code = 1 if self.declined else 0
            self.pending.queue.append(
                new_signal(
                    DBusAddress(path, portal.SERVICE, portal.REQUEST_IFACE),
                    "Response",
                    "ua{sv}",
                    (code, data),
                )
            )
            return new_method_return(msg, "o", (path,))
        return new_method_return(msg)


@pytest.fixture
def portal_env(qapp, monkeypatch, tmp_path):
    bus = FakeBus()
    monkeypatch.setattr(portal.sys, "platform", "linux")
    monkeypatch.setattr(portal, "session_type", lambda: "wayland")
    monkeypatch.setattr(
        portal,
        "_dbus",
        lambda: (
            __import__("jeepney").DBusAddress,
            __import__("jeepney").MatchRule,
            __import__("jeepney").new_method_call,
            (
                lambda: bus,
                __import__("jeepney.io.blocking", fromlist=["unwrap_msg"]).unwrap_msg,
                __import__("jeepney").HeaderFields.path,
            ),
        ),
    )
    return bus, SettingsService(tmp_path / "config.json")


def finish(qtbot, p):
    qtbot.waitUntil(lambda: not p._pending, timeout=3000)


def test_jeepney_wire_signatures():
    from jeepney import DBusAddress, HeaderFields, Message, new_method_call

    address = DBusAddress(portal.PATH, portal.SERVICE, portal.IFACE)
    options = {
        "types": ("u", 1),
        "persist_mode": ("u", 2),
        "restore_token": ("s", "saved"),
        "handle_token": ("s", "token"),
    }
    select = new_method_call(
        address, "SelectDevices", "oa{sv}", (f"{portal.PATH}/session/test/viska", options)
    )
    parsed = Message.from_buffer(select.serialise(serial=7))
    assert parsed.header.fields[HeaderFields.signature] == "oa{sv}"
    assert parsed.body[1] == options
    chord = new_method_call(
        address,
        "NotifyKeyboardKeysym",
        "oa{sv}iu",
        (f"{portal.PATH}/session/test/viska", {}, 0xFFE3, 1),
    )
    parsed = Message.from_buffer(chord.serialise(serial=8))
    assert parsed.header.fields[HeaderFields.signature] == "oa{sv}iu"
    assert parsed.body[2:] == (0xFFE3, 1)


def test_portal_states_and_persistence(portal_env, qtbot):
    bus, settings = portal_env
    p = portal.PortalRemoteDesktopBackend(settings)
    assert p.probe().state == "setup"
    assert [call[0] for call in bus.calls] == ["Get", "Get"]
    assert p.start() and p.portalState == "pending"
    finish(qtbot, p)
    assert p.status == BackendStatus("ready", "allowed")
    assert settings.portal_restore_token_value() == "second"
    assert json.loads(settings.path.read_text())["portal_restore_token"] == "second"
    select = next(call for call in bus.calls if call[0] == "SelectDevices")
    assert select[1][__import__("jeepney").HeaderFields.signature] == "oa{sv}"
    assert select[2][1]["types"] == ("u", 1)
    assert select[2][1]["persist_mode"] == ("u", 2)
    closed = __import__("jeepney").new_signal(
        __import__("jeepney").DBusAddress(p._session, portal.SERVICE, portal.SESSION_IFACE),
        "Closed",
        "a{sv}",
        ({},),
    )
    bus.signals.append(closed)
    assert p.probe().state == "setup"
    assert p.start()
    finish(qtbot, p)
    second = [call for call in bus.calls if call[0] == "SelectDevices"][-1]
    assert second[2][1]["restore_token"] == ("s", "second")
    assert p.inject_prepared("secret")
    chords = [call for call in bus.calls if call[0] == "NotifyKeyboardKeysym"]
    assert [call[2][2:] for call in chords] == [(0xFFE3, 1), (0x76, 1), (0x76, 0), (0xFFE3, 0)]
    assert all(
        call[1][__import__("jeepney").HeaderFields.signature] == "oa{sv}iu" for call in chords
    )


def test_decline_version_and_unavailable(portal_env, qtbot):
    bus, settings = portal_env
    bus.version = 1
    bus.declined = True
    p = portal.PortalRemoteDesktopBackend(settings)
    assert p.start()
    finish(qtbot, p)
    assert p.status.state == "setup" and p.status.detail == "the request was declined"
    bus.declined = False
    assert p.start()
    finish(qtbot, p)
    select = next(call for call in bus.calls if call[0] == "SelectDevices")
    assert "persist_mode" not in select[2][1]
    assert "restore_token" not in select[2][1]
    p._drop_session()
    bus.devices = 0
    assert p.probe().state == "unavailable"


def test_restored_session_starts_on_request(portal_env, qtbot):
    bus, settings = portal_env
    settings.set_portal_restore_token("saved")
    p = portal.PortalRemoteDesktopBackend(settings)
    p.resume_if_saved()
    assert p.portalState == "pending"
    finish(qtbot, p)
    select = next(call for call in bus.calls if call[0] == "SelectDevices")
    assert select[2][1]["restore_token"] == ("s", "saved")


def test_ladder_statuses_and_order(portal_env, monkeypatch):
    monkeypatch.setattr(backends.sys, "platform", "linux")
    monkeypatch.setattr(backends, "session_type", lambda: "wayland")
    monkeypatch.setattr("viska.core.inject.base.session_type", lambda: "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    rungs = backends.default_ladder_backends()
    assert [b.id for b in rungs] == [
        "ydotool",
        "portal-remote-desktop",
        "ibus",
        "wtype",
        "xdotool",
        "clipboard",
    ]
    ladder = InjectionLadder(rungs)
    rungs[1].status = BackendStatus("setup")
    rungs[0].status = BackendStatus("ready")
    assert ladder.autoPasteReady and ladder.autoPasteBackend == "ydotool"
    assert ladder.portalState == "setup"
    flags = {row["id"]: row["applicable"] for row in ladder.statuses()}
    assert flags == {
        "ydotool": True,
        "portal-remote-desktop": True,
        "ibus": False,
        "wtype": False,
        "xdotool": False,
        "clipboard": True,
    }
    rungs[1].status = BackendStatus("unavailable")
    assert not ladder.statuses()[1]["applicable"]


@pytest.mark.parametrize(
    "distro,version,found,daemon,unit,socket,writable,expected,commands",
    [
        ("ubuntu", "24.04", False, False, False, False, False, "too-old", []),
        (
            "ubuntu",
            "26.04",
            False,
            False,
            False,
            False,
            False,
            "install",
            ["sudo apt install ydotool", setup.UDEV, setup.ENABLE],
        ),
        ("debian", "13", False, False, False, False, False, "unsupported", []),
        (
            "arch",
            "",
            False,
            False,
            False,
            False,
            False,
            "install",
            ["sudo pacman -S ydotool", setup.UDEV, setup.ENABLE],
        ),
        (
            "fedora",
            "42",
            False,
            False,
            False,
            False,
            False,
            "install",
            ["sudo dnf install ydotool", setup.UDEV, setup.ENABLE],
        ),
        ("unknown", "", False, False, False, False, False, "unsupported", []),
        ("ubuntu", "26.04", True, False, False, False, False, "too-old", []),
        (
            "ubuntu",
            "26.04",
            True,
            True,
            True,
            False,
            False,
            "enable-service",
            [setup.UDEV, setup.ENABLE],
        ),
        ("ubuntu", "26.04", True, True, True, False, True, "enable-service", [setup.ENABLE]),
        ("ubuntu", "26.04", True, True, True, True, True, "ready", []),
    ],
)
def test_setup_guide(
    monkeypatch,
    tmp_path,
    distro,
    version,
    found,
    daemon,
    unit,
    socket,
    writable,
    expected,
    commands,
):
    release = tmp_path / "os-release"
    release.write_text(f'ID="{distro}"\nVERSION_ID="{version}"\n')
    monkeypatch.setattr(setup, "OS_RELEASE", release)
    monkeypatch.setattr(
        setup.shutil,
        "which",
        lambda binary: binary if {"ydotool": found, "ydotoold": daemon}.get(binary) else None,
    )
    monkeypatch.setattr(setup, "UNIT", SimpleNamespace(exists=lambda: unit))
    monkeypatch.setattr(
        setup.YdotoolBackend, "socket_path", lambda self: SimpleNamespace(exists=lambda: socket)
    )
    monkeypatch.setattr(setup.os, "access", lambda *_args: writable)
    monkeypatch.setattr(setup, "PACKAGED_RULE", SimpleNamespace(exists=lambda: False))
    guide = setup.setup_guide()
    assert guide == {
        "state": expected,
        "commands": commands,
        "canEnableService": daemon and unit and not socket,
    }


def test_setup_guide_uses_the_packaged_rule(monkeypatch, tmp_path):
    release = tmp_path / "os-release"
    release.write_text('ID="ubuntu"\nVERSION_ID="26.04"\n')
    monkeypatch.setattr(setup, "OS_RELEASE", release)
    monkeypatch.setattr(setup.shutil, "which", lambda binary: binary)
    monkeypatch.setattr(setup, "UNIT", SimpleNamespace(exists=lambda: True))
    monkeypatch.setattr(
        setup.YdotoolBackend, "socket_path", lambda self: SimpleNamespace(exists=lambda: False)
    )
    monkeypatch.setattr(setup.os, "access", lambda *_args: False)
    monkeypatch.setattr(setup, "PACKAGED_RULE", SimpleNamespace(exists=lambda: True))
    assert setup.setup_guide()["commands"] == [setup.TRIGGER, setup.ENABLE]


def test_uinput_rule_never_grants_keyboard_reading():
    rule = (REPO_ROOT / "packaging/linux/60-viska-uinput.rules").read_text()
    lines = [line for line in rule.splitlines() if line and not line.startswith("#")]
    assert lines == [setup.UINPUT_RULE]
    assert "input" not in setup.UDEV.replace("uinput", "")
    assert "usermod" not in setup.UDEV


def test_service_and_too_old(qapp, monkeypatch):
    monkeypatch.setattr(
        backends.shutil, "which", lambda executable: executable if executable == "ydotool" else None
    )
    assert backends.YdotoolBackend().probe() == BackendStatus(
        "unavailable", "this ydotool version is too old (no ydotoold)"
    )
    ladder = InjectionLadder([])
    calls = []
    monkeypatch.setattr(
        "viska.core.inject.base.subprocess.run",
        lambda cmd, **kwargs: calls.append((cmd, kwargs)) or SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(ladder, "probe_all", lambda: calls.append("probe"))
    assert ladder.enableYdotoolService()
    assert calls[0][0] == ["systemctl", "--user", "enable", "--now", "ydotool.service"]
    assert calls[0][1]["timeout"] == 10 and calls[1] == "probe"


def test_keycode_fallback_when_keysyms_are_rejected(portal_env, qtbot):
    bus, settings = portal_env
    p = portal.PortalRemoteDesktopBackend(settings)
    assert p.start()
    finish(qtbot, p)
    bus.reject = {"NotifyKeyboardKeysym"}
    assert p.inject_prepared("text")
    codes = [call[2][2:] for call in bus.calls if call[0] == "NotifyKeyboardKeycode"]
    assert codes == [(29, 1), (47, 1), (47, 0), (29, 0)]
    bus.reject = {"NotifyKeyboardKeysym", "NotifyKeyboardKeycode"}
    assert not p.inject_prepared("text")


def test_portal_press_enter_keysym_and_keycode_fallback(portal_env, qtbot):
    bus, settings = portal_env
    p = portal.PortalRemoteDesktopBackend(settings)
    assert p.start()
    finish(qtbot, p)
    assert p.press_enter()
    symbols = [call[2][2:] for call in bus.calls if call[0] == "NotifyKeyboardKeysym"]
    assert symbols == [(0xFF0D, 1), (0xFF0D, 0)]
    bus.reject.add("NotifyKeyboardKeysym")
    assert p.press_enter()
    codes = [call[2][2:] for call in bus.calls if call[0] == "NotifyKeyboardKeycode"]
    assert codes == [(28, 1), (28, 0)]
    bus.reject.add("NotifyKeyboardKeycode")
    assert not p.press_enter()
