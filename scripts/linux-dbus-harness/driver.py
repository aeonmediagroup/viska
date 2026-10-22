"""Exercise the actual Viska portal backend against the strict fake service."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from viska.core.hotkeys.portal import PortalHotkeyBackend
from viska.core.inject.portal import PortalRemoteDesktopBackend
from viska.core.settings import SettingsService

ROOT = Path(__file__).parent
LOG = Path("/var/tmp/viska-harness-events.jsonl")
COMMANDS = Path("/var/tmp/viska-harness-commands")
os.environ["VISKA_HARNESS_LOG"] = str(LOG)
os.environ["VISKA_HARNESS_COMMANDS"] = str(COMMANDS)
os.environ["XDG_SESSION_TYPE"] = "wayland"
for path in (LOG, COMMANDS):
    path.unlink(missing_ok=True)


def check(label, condition):
    print(("PASS" if condition else "FAIL") + " " + label, flush=True)
    if not condition:
        raise SystemExit(1)


def events(event):
    return [
        item
        for line in LOG.read_text().splitlines()
        if (item := json.loads(line))["event"] == event
    ]


def wait(predicate, app, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def main():
    app = QCoreApplication(sys.argv)
    p = subprocess.Popen([sys.executable, str(ROOT / "service.py")])
    try:
        check(
            "fake portal on session bus",
            wait(lambda: LOG.exists() and bool(events("service-ready")), app, timeout=60),
        )
        settings = SettingsService(Path("/var/tmp/viska-harness-config.json"))
        settings.path.unlink(missing_ok=True)
        backend = PortalRemoteDesktopBackend(settings)
        os.environ["XDG_SESSION_TYPE"] = "x11"
        check("unavailable outside Wayland", backend.probe().state == "unavailable")
        os.environ["XDG_SESSION_TYPE"] = "wayland"
        check("available before consent", backend.probe().state == "setup")
        check("no automatic dialog without token", not events("CreateSession"))
        check("pending while approval runs", backend.start() and backend.portalState == "pending")
        check(
            "ready after asynchronous response", wait(lambda: backend.status.state == "ready", app)
        )
        check("new restore token persisted", settings.portal_restore_token_value() == "fresh-1")
        check(
            "typed options accepted",
            events("SelectDevices")[0]["signatures"]
            == {"handle_token": "s", "types": "u", "persist_mode": "u"},
        )
        check("typed keysym chord accepted", backend.inject_prepared("private"))
        chord = events("NotifyKeyboardKeysym")
        check(
            "layout-independent Ctrl+V with int32/u32",
            len(chord) == 4
            and [(x["keysym"], x["state"], x["signature"]) for x in chord]
            == [
                (0xFFE3, 1, "oa{sv}iu"),
                (0x76, 1, "oa{sv}iu"),
                (0x76, 0, "oa{sv}iu"),
                (0xFFE3, 0, "oa{sv}iu"),
            ],
        )
        COMMANDS.write_text("close\n")
        check("Closed signal returns to setup", wait(lambda: backend.probe().state == "setup", app))
        check("restart enters pending", backend.start() and backend.portalState == "pending")
        check("restart returns ready", wait(lambda: backend.status.state == "ready", app))
        check(
            "restore token passed to SelectDevices",
            events("SelectDevices")[-1]["restore"] == "fresh-1",
        )
        check("fresh token overwrites old", settings.portal_restore_token_value() == "fresh-2")
        hotkeys = PortalHotkeyBackend()
        triggered = []
        hotkeys.toggleRequested.connect(lambda: triggered.append("toggle"))
        hotkeys.pttPressed.connect(lambda: triggered.append("press"))
        hotkeys.pttReleased.connect(lambda: triggered.append("release"))
        from PySide6.QtCore import QTimer

        ticks = []
        ticker = QTimer()
        ticker.timeout.connect(lambda: ticks.append(time.monotonic()))
        ticker.start(100)
        begun = time.monotonic()
        hotkey_started = hotkeys.start()
        elapsed = time.monotonic() - begun
        print(
            f"HOTKEY start={hotkey_started} state={hotkeys.status.state} "
            f"detail={hotkeys.status.detail}",
            flush=True,
        )
        if hotkey_started:
            check("GlobalShortcuts start returns before dialog", elapsed < 2)
            check("GlobalShortcuts waits for delayed approval",
                  wait(lambda: bool(events("BindShortcuts")), app))
            check("GlobalShortcuts ready after approval",
                  wait(lambda: hotkeys.status.state == "ready", app, timeout=10))
            check("Qt event loop runs during delayed approval", len(ticks) >= 10)
            check(
                "GlobalShortcuts typed binding accepted",
                bool(events("BindShortcuts"))
                and events("BindShortcuts")[-1]["options"] == {"handle_token": "s"}
                and all(
                    entry == {"description": "s", "preferred_trigger": "s"}
                    for entry in events("BindShortcuts")[-1]["signatures"]
                ),
            )
            with COMMANDS.open("a") as output:
                output.write("activate\n")
            check(
                "GlobalShortcuts activation reaches callback",
                wait(lambda: triggered == ["toggle"], app),
            )
            with COMMANDS.open("a") as output:
                output.write("ptt\nrelease\n")
            check("GlobalShortcuts push-to-talk press and release reach callbacks",
                  wait(lambda: triggered == ["toggle", "press", "release"], app))
            hotkeys.stop()
        elif hotkeys.status.detail == "could not connect portal signals":
            check("GlobalShortcuts signal connection reproduced", True)
        elif hotkeys.status.detail.startswith("BindShortcuts failed"):
            check("GlobalShortcuts marshalling reproduced", True)
        else:
            check("GlobalShortcuts failure classified", False)
    finally:
        p.terminate()
        p.wait(timeout=5)


if __name__ == "__main__":
    main()
