"""CLI entrypoint: `viska [--toggle|--start|--stop|--settings]`.

A verb is delivered to the running instance — D-Bus first, then the
local socket channel (covers sessions without a usable bus). This is
also the GNOME-<48 hotkey fallback: bind a system shortcut to
`viska --toggle`. Without a verb the GUI starts.
"""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QCoreApplication

from viska import APP_ID, __version__
from viska.core.ipc import SingleInstance

VERBS = ("toggle", "start", "stop", "settings")

_VERB_HELP = {
    "toggle": "start or stop dictation in the running instance",
    "start": "start dictation in the running instance",
    "stop": "stop dictation in the running instance",
    "settings": "open the settings of the running instance",
}

_DBUS_METHODS = {
    "toggle": "Toggle",
    "start": "StartListening",
    "stop": "StopListening",
    "settings": "ShowSettings",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="viska",
        description="System-wide speech-to-text for Linux. Run without flags to start the app.",
    )
    group = parser.add_mutually_exclusive_group()
    for verb in VERBS:
        group.add_argument(f"--{verb}", action="store_true", help=_VERB_HELP[verb])
    parser.add_argument("--version", action="version", version=f"viska {__version__}")
    return parser


def picked_verb(args: argparse.Namespace) -> str | None:
    return next((verb for verb in VERBS if getattr(args, verb)), None)


def _deliver_dbus(verb: str) -> bool:
    if sys.platform == "win32":
        return False
    from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

    from viska.dbusapi import OBJECT_PATH

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return False
    iface = QDBusInterface(APP_ID, OBJECT_PATH, APP_ID, bus)
    if not iface.isValid():
        return False
    reply = iface.call(_DBUS_METHODS[verb])
    return reply.type() != QDBusMessage.MessageType.ErrorMessage


def deliver_verb(verb: str, socket_name: str | None = None) -> bool:
    """True once the running instance accepted the verb."""
    if _deliver_dbus(verb):
        return True
    return SingleInstance(socket_name).send(verb)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    verb = picked_verb(args)
    if verb is None:
        from viska.app import main as run_app

        return run_app()
    # QtDBus and QLocalSocket want an application object around.
    QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
    if deliver_verb(verb):
        return 0
    print("viska: no running instance to talk to (start it with `viska`)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
