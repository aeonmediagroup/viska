"""RemoteDesktop consent, ladder status and ydotool setup regression tests."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from PySide6.QtDBus import QDBusMessage

import viska.core.inject.backends as backends
import viska.core.inject.portal as portal
import viska.core.inject.setup as setup
from viska.core.inject.base import InjectionLadder
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus


class FakeBus:
    def __init__(self) -> None:
        self.calls: list[QDBusMessage] = []
        self.connections: list[tuple] = []
        self.responses: list[str] = []
        self.keyboard_error = False

    def isConnected(self) -> bool:
        return True

    def baseService(self) -> str:
        return ":1.70"

    def connect(self, *args) -> bool:
        self.connections.append(args)
        return True

    def disconnect(self, *args) -> bool:
        return True

    def call(self, msg, *args):
        del args
        self.calls.append(msg)
        if msg.member() == "NotifyKeyboardKeysym" and self.keyboard_error:
            raise RuntimeError("keyboard unavailable")
        reply = QDBusMessage.createSignal("/unused", "x", "reply")
        if msg.member() in ("CreateSession", "SelectDevices", "Start"):
            reply.setArguments([self.responses.pop(0)])
        return reply


class FakeIface:
    version = 2
    devices = 1

    def __init__(self, *_args) -> None:
        pass

    def isValid(self) -> bool:
        return True

    def property(self, name):
        return self.version if name == "version" else self.devices


@pytest.fixture
def portal_env(qapp, monkeypatch, tmp_path):
    bus = FakeBus()
    monkeypatch.setattr(portal.sys, "platform", "linux")
    monkeypatch.setattr(portal, "session_type", lambda: "wayland")
    monkeypatch.setattr(portal.QDBusConnection, "sessionBus", lambda: bus)
    monkeypatch.setattr(portal, "QDBusInterface", FakeIface)
    settings = SettingsService(tmp_path / "config.json")
    return bus, settings


def respond(backend, code, data):
    reply = QDBusMessage.createSignal(backend._request_path, portal.REQUEST_IFACE, "Response")
    reply.setArguments([code, data])
    backend.onResponse(reply)


def begin(backend, bus):
    bus.responses.append("/org/freedesktop/portal/desktop/request/1_70/viska_remote_2")
    assert backend.start()
    assert backend.portalState == "pending"
    respond(backend, 0, {"session_handle": "/org/freedesktop/portal/desktop/session/1_70/viska"})
    bus.responses.append("/org/freedesktop/portal/desktop/request/1_70/viska_remote_3")


def test_portal_states_and_persistence(portal_env):
    bus, settings = portal_env
    p = portal.PortalRemoteDesktopBackend(settings)
    assert p.probe().state == "setup"
    assert not bus.calls  # no implicit approval dialog without a saved token
    bus.responses.extend(
        f"/org/freedesktop/portal/desktop/request/1_70/viska_remote_{n}" for n in (2, 3, 4)
    )
    assert p.start()
    assert p.portalState == "pending"
    respond(p, 0, {"session_handle": "/org/freedesktop/portal/desktop/session/1_70/viska"})
    assert bus.calls[-1].member() == "SelectDevices"
    assert bus.calls[-1].arguments()[1].__class__.__name__ == "QDBusArgument"
    respond(p, 0, {})
    assert bus.calls[-1].member() == "Start"
    respond(p, 0, {"devices": 1, "restore_token": "first"})
    assert p.status == BackendStatus("ready", "allowed")
    assert settings.portal_restore_token_value() == "first"
    assert json.loads(settings.path.read_text())["portal_restore_token"] == "first"
    closed = QDBusMessage.createSignal(
        "/org/freedesktop/portal/desktop/session/1_70/viska", portal.SESSION_IFACE, "Closed"
    )
    p.onClosed(closed)
    assert p.status.state == "setup"
    bus.responses.extend(
        f"/org/freedesktop/portal/desktop/request/1_70/viska_remote_{n}" for n in (6, 7, 8)
    )
    assert p.start()
    respond(p, 0, {"session_handle": "/org/freedesktop/portal/desktop/session/1_70/second"})
    assert bus.calls[-1].arguments()[1].__class__.__name__ == "QDBusArgument"
    respond(p, 0, {})
    respond(p, 0, {"devices": 1, "restore_token": "second"})
    assert settings.portal_restore_token_value() == "second"
    assert p.inject_prepared("private")
    keys = [m.arguments()[2:] for m in bus.calls if m.member() == "NotifyKeyboardKeysym"]
    assert keys == [[0xFFE3, 1], [0x76, 1], [0x76, 0], [0xFFE3, 0]]
    p._timeout.stop()


def test_decline_and_version_one(portal_env, monkeypatch):
    bus, settings = portal_env
    FakeIface.version = 1
    try:
        p = portal.PortalRemoteDesktopBackend(settings)
        bus.responses.append("/org/freedesktop/portal/desktop/request/1_70/viska_remote_2")
        assert p.start()
        respond(p, 1, {})
        assert p.portalState == "setup" and p.status.detail == "the request was declined"
        bus.responses.extend(
            f"/org/freedesktop/portal/desktop/request/1_70/viska_remote_{n}" for n in (4, 5, 6)
        )
        assert p.start()
        respond(p, 0, {"session_handle": "/org/freedesktop/portal/desktop/session/1_70/s"})
        assert p._version == 1
        assert bus.calls[-1].arguments()[1].__class__.__name__ == "QDBusArgument"
        p._failed()
        monkeypatch.setattr(FakeIface, "devices", 0)
        assert p.probe().state == "unavailable"
    finally:
        FakeIface.version = 2


def test_restored_session_starts_on_request(portal_env):
    bus, settings = portal_env
    settings.set_portal_restore_token("saved")
    p = portal.PortalRemoteDesktopBackend(settings)
    bus.responses.append("/org/freedesktop/portal/desktop/request/1_70/viska_remote_2")
    p.resume_if_saved()
    assert p.portalState == "pending"
    p._failed()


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
            ["sudo apt install ydotool", setup.GROUP, setup.ENABLE],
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
            ["sudo pacman -S ydotool", setup.UDEV, setup.GROUP, setup.ENABLE],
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
            ["sudo dnf install ydotool", setup.UDEV, setup.GROUP, setup.ENABLE],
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
            [setup.GROUP, setup.ENABLE],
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
    guide = setup.setup_guide()
    assert guide == {
        "state": expected,
        "commands": commands,
        "canEnableService": daemon and unit and not socket,
    }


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
