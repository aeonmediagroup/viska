"""CLI entrypoint: `viska [--toggle|--start|--stop|--settings|--host]`.

`viska --host [--port N]` runs the headless host server (host mode) instead.

A verb is delivered to the running instance — D-Bus first, then the
local socket channel (covers sessions without a usable bus). This is
also the GNOME-<48 hotkey fallback: bind a system shortcut to
`viska --toggle`. Without a verb the GUI starts.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from viska import APP_ID, __version__

VERBS = ("toggle", "translate", "command", "start", "stop", "cancel", "status", "settings")

_VERB_HELP = {
    "toggle": "start or stop dictation in the running instance",
    "translate": "start or stop a dictation that is translated",
    "command": "rewrite the selected text using a spoken instruction",
    "start": "start dictation in the running instance",
    "stop": "stop dictation in the running instance",
    "cancel": "discard the current recording in the running instance",
    "status": "print the running instance's status as JSON",
    "settings": "open the settings of the running instance",
}

_DBUS_METHODS = {
    "toggle": "Toggle",
    "translate": "Translate",
    "command": "Command",
    "start": "StartListening",
    "stop": "StopListening",
    "cancel": "Cancel",
    "status": "Status",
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
    group.add_argument(
        "--smoke-test",
        action="store_true",
        help="run the packaged QML and local-engine self-test",
    )
    group.add_argument(
        "--host",
        action="store_true",
        help="run the host server headless (no window): serve the speech engines "
        "to other devices on 127.0.0.1, for tailscale serve",
    )
    parser.add_argument(
        "--port", type=int, help="with --host: listen on this port instead of host_port"
    )
    parser.add_argument("--model", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--audio", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--report", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--smoke-language", default="auto", help=argparse.SUPPRESS)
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


def request_status(socket_name: str | None = None) -> str | None:
    if sys.platform != "win32":
        from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

        from viska.dbusapi import OBJECT_PATH

        bus = QDBusConnection.sessionBus()
        if bus.isConnected():
            iface = QDBusInterface(APP_ID, OBJECT_PATH, APP_ID, bus)
            if iface.isValid():
                reply = iface.call("Status")
                if reply.type() != QDBusMessage.MessageType.ErrorMessage:
                    arguments = reply.arguments()
                    if arguments:
                        return str(arguments[0])
    from viska.core.ipc import SingleInstance

    return SingleInstance(socket_name).request_status()


def deliver_verb(verb: str, socket_name: str | None = None) -> bool:
    """True once the running instance accepted the verb."""
    if _deliver_dbus(verb):
        return True
    from viska.core.ipc import SingleInstance

    return SingleInstance(socket_name).send(verb)


def main(argv: list[str] | None = None) -> int:
    from viska.core.startup import (
        configure_windowed_stdio,
        initialize_logging,
        show_startup_error,
        smoke_log_path,
    )

    configure_windowed_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    raw_args = sys.argv[1:] if argv is None else argv
    log_path = initialize_logging(smoke_log_path(raw_args))
    smoke_paths = (args.model, args.audio, args.report)
    if args.smoke_test:
        if any(path is None for path in smoke_paths):
            parser.error("--smoke-test requires --model, --audio and --report")
        from viska.core.smoke import run_smoke_test

        return run_smoke_test(args.model, args.audio, args.report, args.smoke_language)
    if any(path is not None for path in smoke_paths):
        parser.error("--model, --audio and --report require --smoke-test")
    if args.smoke_language != "auto":
        parser.error("--smoke-language requires --smoke-test")
    if args.port is not None and not args.host:
        parser.error("--port requires --host")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.host:
        from viska.host.headless import run_headless

        return run_headless(args.port)
    verb = picked_verb(args)
    if verb is None:
        try:
            from viska.app import main as run_app
        except Exception:
            logging.getLogger("viska").exception("startup import failed")
            show_startup_error(log_path)
            return 1

        return run_app(log_path=log_path)
    # QtDBus and QLocalSocket want an application object around.
    from PySide6.QtCore import QCoreApplication

    QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
    if verb == "status":
        response = request_status()
        if response is None:
            print(json.dumps({"state": "not_running"}))
            return 3
        print(response)
        return 0
    if deliver_verb(verb):
        return 0
    print("viska: no running instance to talk to (start it with `viska`)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
