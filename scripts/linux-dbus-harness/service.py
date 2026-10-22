# ruff: noqa: F821, F722, UP037
"""Strict fake portal; dbus-next validates method and property signatures on the wire."""

import asyncio
import json
import os
from pathlib import Path

from dbus_next import BusType, DBusError, PropertyAccess, Variant
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, dbus_property, method, signal

PATH = "/org/freedesktop/portal/desktop"
SESSION = f"{PATH}/session/test/viska"
LOG = Path(os.environ["VISKA_HARNESS_LOG"])


def record(event, **data):
    with LOG.open("a") as out:
        out.write(json.dumps({"event": event, **data}) + "\n")


def validate_options(options, expected):
    for key, kind in expected.items():
        if key not in options or options[key].signature != kind:
            raise DBusError("org.freedesktop.portal.Error.InvalidArgument", f"{key} must be {kind}")
    for key, value in options.items():
        if key not in expected and key != "restore_token":
            raise DBusError("org.freedesktop.portal.Error.InvalidArgument", f"unexpected {key}")
        if key == "restore_token" and value.signature != "s":
            raise DBusError(
                "org.freedesktop.portal.Error.InvalidArgument", "restore_token must be s"
            )


class Request(ServiceInterface):
    def __init__(self, bus, path, results, response=0):
        super().__init__("org.freedesktop.portal.Request")
        self.bus = bus
        self.path = path
        self.results = results
        self.response = response

    @signal()
    def Response(self) -> "ua{sv}":
        return [self.response, self.results]

    def emit_later(self):
        asyncio.get_event_loop().call_later(0.1, self.Response)


class Session(ServiceInterface):
    def __init__(self):
        super().__init__("org.freedesktop.portal.Session")

    @signal()
    def Closed(self) -> "a{sv}":
        return {}


class RemoteDesktop(ServiceInterface):
    def __init__(self, bus, session):
        super().__init__("org.freedesktop.portal.RemoteDesktop")
        self.bus = bus
        self.session = session
        self.started = 0
        self.restores = []

    @dbus_property(access=PropertyAccess.READ)
    def version(self) -> "u":
        return 2

    @dbus_property(access=PropertyAccess.READ)
    def AvailableDeviceTypes(self) -> "u":
        return 7

    def request(self, options, results):
        path = f"{PATH}/request/{options['handle_token'].value}"
        request = Request(self.bus, path, results)
        self.bus.export(path, request)
        request.emit_later()
        return path

    @method()
    def CreateSession(self, options: "a{sv}") -> "o":
        validate_options(options, {"handle_token": "s", "session_handle_token": "s"})
        record("CreateSession", signatures={k: v.signature for k, v in options.items()})
        return self.request(options, {"session_handle": Variant("o", SESSION)})

    @method()
    def SelectDevices(self, session: "o", options: "a{sv}") -> "o":
        if session != SESSION:
            raise DBusError("org.freedesktop.portal.Error.InvalidArgument", "bad session")
        validate_options(options, {"handle_token": "s", "types": "u", "persist_mode": "u"})
        if options["types"].value != 1 or options["persist_mode"].value != 2:
            raise DBusError(
                "org.freedesktop.portal.Error.InvalidArgument", "bad keyboard/persistence"
            )
        restore = options.get("restore_token")
        self.restores.append(restore.value if restore else "")
        record(
            "SelectDevices",
            signatures={k: v.signature for k, v in options.items()},
            restore=self.restores[-1],
        )
        return self.request(options, {})

    @method()
    def Start(self, session: "o", parent: "s", options: "a{sv}") -> "o":
        if session != SESSION or parent:
            raise DBusError("org.freedesktop.portal.Error.InvalidArgument", "bad session/parent")
        validate_options(options, {"handle_token": "s"})
        self.started += 1
        record("Start", signatures={k: v.signature for k, v in options.items()})
        return self.request(
            options,
            {"devices": Variant("u", 1), "restore_token": Variant("s", f"fresh-{self.started}")},
        )

    @method()
    def NotifyKeyboardKeysym(self, session: "o", options: "a{sv}", keysym: "i", state: "u"):
        if session != SESSION or options:
            raise DBusError("org.freedesktop.portal.Error.InvalidArgument", "bad session/options")
        record("NotifyKeyboardKeysym", signature="oa{sv}iu", keysym=keysym, state=state)

    def close(self):
        self.session.Closed()
        record("Closed")


class GlobalShortcuts(ServiceInterface):
    def __init__(self, bus):
        super().__init__("org.freedesktop.portal.GlobalShortcuts")
        self.bus = bus

    @dbus_property(access=PropertyAccess.READ)
    def version(self) -> "u":
        return 1

    @method()
    def CreateSession(self, options: "a{sv}") -> "o":
        validate_options(options, {"handle_token": "s", "session_handle_token": "s"})
        record("HotkeyCreateSession", signatures={k: v.signature for k, v in options.items()})
        path = f"{PATH}/request/hotkeys"
        request = Request(self.bus, path, {"session_handle": Variant("o", SESSION)})
        self.bus.export(path, request)
        request.emit_later()
        return path

    @method()
    def BindShortcuts(
        self, session: "o", shortcuts: "a(sa{sv})", parent: "s", options: "a{sv}"
    ) -> "o":
        if session != SESSION or parent or len(shortcuts) != 4:
            raise DBusError("org.freedesktop.portal.Error.InvalidArgument", "invalid shortcuts")
        validate_options(options, {"handle_token": "s"})
        for shortcut_id, shortcut_options in shortcuts:
            if not shortcut_id or set(shortcut_options) != {"description", "preferred_trigger"}:
                raise DBusError("org.freedesktop.portal.Error.InvalidArgument", "invalid shortcut")
            if any(value.signature != "s" for value in shortcut_options.values()):
                raise DBusError(
                    "org.freedesktop.portal.Error.InvalidArgument", "invalid shortcut type"
                )
        record(
            "BindShortcuts",
            signatures=[{k: v.signature for k, v in entry[1].items()} for entry in shortcuts],
            options={k: v.signature for k, v in options.items()},
        )
        path = f"{PATH}/request/bind"
        request = Request(self.bus, path, {})
        self.bus.export(path, request)
        request.emit_later()
        return path

    @method()
    def ListShortcuts(self, session: "o", options: "a{sv}") -> "o":
        return f"{PATH}/request/list"

    @signal()
    def Activated(self, shortcut_id="toggle-dictation") -> "osta{sv}":
        return [SESSION, shortcut_id, 1, {}]

    @signal()
    def Deactivated(self) -> "osta{sv}":
        return [SESSION, "push-to-talk", 2, {}]



async def main():
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    session = Session()
    remote = RemoteDesktop(bus, session)
    hotkeys = GlobalShortcuts(bus)
    bus.export(PATH, remote)
    bus.export(PATH, hotkeys)
    bus.export(SESSION, session)
    await bus.request_name("org.freedesktop.portal.Desktop")
    record("service-ready")
    commands = Path(os.environ["VISKA_HARNESS_COMMANDS"])
    handled = 0
    while True:
        await asyncio.sleep(0.02)
        if commands.exists():
            lines = commands.read_text().splitlines()
            for command in lines[handled:]:
                if command == "close":
                    remote.close()
                elif command == "activate":
                    hotkeys.Activated()
                    record("Activated")
                elif command == "ptt":
                    hotkeys.Activated("push-to-talk")
                    record("PttActivated")
                elif command == "release":
                    hotkeys.Deactivated()
                    record("Deactivated")
            handled = len(lines)


if __name__ == "__main__":
    asyncio.run(main())
