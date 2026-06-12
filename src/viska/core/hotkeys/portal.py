"""XDG GlobalShortcuts portal backend (the sanctioned Wayland path).

Mature on Plasma 6: the user gets a bind dialog once, the shortcuts then
show up in System Settings. Activated/Deactivated pairs give us real
push-to-talk. GNOME supports it from 48 and is known flaky — the CLI
fallback (`viska --toggle` on a system shortcut) always remains.

Verified on the Kubuntu VM only; macOS has no session bus.
"""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend, session_type

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_IFACE = "org.freedesktop.portal.GlobalShortcuts"

TOGGLE_ID = "toggle-dictation"
PTT_ID = "push-to-talk"


class PortalHotkeyBackend(HotkeyBackend):
    id = "portal"
    name = "XDG GlobalShortcuts portal"
    capabilities = Capability.TOGGLE | Capability.PUSH_TO_TALK

    def __init__(
        self,
        toggle_trigger: str = "CTRL+ALT+d",
        ptt_trigger: str = "CTRL+ALT+space",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._toggle_trigger = toggle_trigger
        self._ptt_trigger = ptt_trigger
        self._session_handle: str | None = None
        self._bus: QDBusConnection | None = None

    def probe(self) -> BackendStatus:
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            status = BackendStatus(
                "unavailable", "no D-Bus session bus", "Run inside a desktop session."
            )
        else:
            iface = QDBusInterface(PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, bus)
            version = iface.property("version") if iface.isValid() else None
            if version:
                status = BackendStatus("ready", f"portal v{version}")
            else:
                status = BackendStatus(
                    "unavailable",
                    "GlobalShortcuts portal not provided",
                    "Plasma 6 or GNOME 48+ provide it; otherwise bind a system "
                    "shortcut to `viska --toggle`.",
                )
        self._set_status(status)
        return status

    def start(self) -> bool:
        if not self.probe().usable:
            return False
        bus = QDBusConnection.sessionBus()
        self._bus = bus
        sender = bus.baseService().removeprefix(":").replace(".", "_")
        token = "viska_hotkeys"
        self._session_handle = (
            f"/org/freedesktop/portal/desktop/session/{sender}/{token}"
        )
        iface = QDBusInterface(PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, bus)
        reply = iface.call(
            "CreateSession",
            {"handle_token": "viska_req", "session_handle_token": token},
        )
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            self._set_status(
                BackendStatus("unavailable", f"CreateSession failed: {reply.errorMessage()}")
            )
            return False
        # The bind dialog appears once; Plasma remembers the consent.
        iface.call(
            "BindShortcuts",
            self._session_handle,
            [
                (TOGGLE_ID, {
                    "description": self.tr("Toggle dictation"),
                    "preferred_trigger": self._toggle_trigger,
                }),
                (PTT_ID, {
                    "description": self.tr("Push to talk"),
                    "preferred_trigger": self._ptt_trigger,
                }),
            ],
            "",  # parent window
            {"handle_token": "viska_bind"},
        )
        # PySide6 accepts a Python callable here; the stubs only know the
        # QObject+SLOT overloads.
        bus.connect(
            PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, "Activated", self._on_activated
        )  # type: ignore[call-overload]
        bus.connect(
            PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, "Deactivated", self._on_deactivated
        )  # type: ignore[call-overload]
        return True

    def stop(self) -> None:
        if self._bus is not None:
            self._bus.disconnect(
                PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, "Activated", self._on_activated
            )  # type: ignore[call-overload]
            self._bus.disconnect(
                PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, "Deactivated", self._on_deactivated
            )  # type: ignore[call-overload]
            self._bus = None
        self._session_handle = None

    # Portal signal payload: (session_handle: o, shortcut_id: s, timestamp: t, options: a{sv})
    def _on_activated(self, *args: Any) -> None:
        shortcut_id = str(args[1]) if len(args) > 1 else ""
        if shortcut_id == TOGGLE_ID:
            self.toggleRequested.emit()
        elif shortcut_id == PTT_ID:
            self.pttPressed.emit()

    def _on_deactivated(self, *args: Any) -> None:
        shortcut_id = str(args[1]) if len(args) > 1 else ""
        if shortcut_id == PTT_ID:
            self.pttReleased.emit()


def prefers_portal() -> bool:
    """Portal first on Wayland; X11 grabs are more reliable there."""
    return session_type() == "wayland" or bool(os.environ.get("VISKA_FORCE_PORTAL"))
