"""XDG GlobalShortcuts portal backend (the sanctioned Wayland path).

Mature on Plasma 6: the user gets a bind dialog once, the shortcuts then
show up in System Settings. Activated/Deactivated pairs give us real
push-to-talk. GNOME supports it from 48 and is known flaky — the CLI
fallback (`viska --toggle` on a system shortcut) always remains.

Field-tested on KDE Wayland (first Kubuntu run): everything here is
defensive. start() never raises — any portal trouble becomes an
unavailable status with the CLI fallback hint, and the app keeps
starting. PySide6's D-Bus marshalling of the a(sa{sv}) shortcuts list
is the fragile part; it is attempted via QDBusArgument and failure
degrades cleanly.
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import Any

from PySide6.QtCore import SLOT as QT_SLOT
from PySide6.QtCore import QEventLoop, QMetaType, QObject, QTimer, Slot
from PySide6.QtDBus import (
    QDBusArgument,
    QDBusConnection,
    QDBusInterface,
    QDBusMessage,
    QDBusObjectPath,
)

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend, session_type

log = logging.getLogger("viska.hotkeys.portal")

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_IFACE = "org.freedesktop.portal.GlobalShortcuts"

TOGGLE_ID = "toggle-dictation"
PTT_ID = "push-to-talk"
LANGUAGE_ID = "switch-language"
TOGGLE_ALT_ID = "toggle-dictation-alt"

CLI_HINT = "Bind a system shortcut to `viska --toggle` as a fallback."


class PortalHotkeyBackend(HotkeyBackend):
    id = "portal"
    name = "XDG GlobalShortcuts portal"
    capabilities = Capability.TOGGLE | Capability.PUSH_TO_TALK

    def __init__(
        self,
        toggle_trigger: str = "CTRL+ALT+d",
        ptt_trigger: str = "CTRL+ALT+space",
        language_trigger: str = "CTRL+ALT+SHIFT+l",
        toggle_alt_trigger: str = "CTRL+ALT+SHIFT+d",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._toggle_trigger = toggle_trigger
        self._ptt_trigger = ptt_trigger
        self._language_trigger = language_trigger
        self._toggle_alt_trigger = toggle_alt_trigger
        self._session_handle: str | None = None
        self._bus: QDBusConnection | None = None
        self._connected_slots: dict[str, tuple[str, bytes]] = {}
        self._request_loop: QEventLoop | None = None
        self._response_session_handle: str | None = None

    def probe(self) -> BackendStatus:
        try:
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
                        "Plasma 6 or GNOME 48+ provide it; otherwise " + CLI_HINT,
                    )
        except Exception as exc:
            status = BackendStatus("unavailable", f"portal probe failed: {exc}", CLI_HINT)
        self._set_status(status)
        return status

    def start(self) -> bool:
        """Never raises: portal trouble degrades to a status + CLI hint."""
        try:
            return self._start()
        except Exception as exc:
            log.warning("portal backend failed to start: %s", type(exc).__name__)
            self._set_status(
                BackendStatus("unavailable", f"portal error: {exc}", CLI_HINT)
            )
            self.stop()
            return False

    def _start(self) -> bool:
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
                BackendStatus(
                    "unavailable",
                    f"CreateSession failed: {reply.errorMessage()}",
                    CLI_HINT,
                )
            )
            return False
        self._resolve_session_handle(bus, reply)

        # Receiver+slot form. Field log (PySide6 6.11, KDE Wayland): the
        # "1"-prefixed C++ SLOT macro form is REJECTED ("wrong argument
        # values") — the binding wants the bare method signature. Try
        # bare first, prefixed as fallback for older builds.
        activated = self._connect_signal(bus, "Activated", "onActivated(QDBusMessage)")
        deactivated = self._connect_signal(bus, "Deactivated", "onDeactivated(QDBusMessage)")
        if not (activated and deactivated):
            self._set_status(
                BackendStatus("unavailable", "could not connect portal signals", CLI_HINT)
            )
            self.stop()
            return False

        if not self._bind_shortcuts(iface):
            self._set_status(
                BackendStatus(
                    "unavailable",
                    "BindShortcuts failed (PySide6 D-Bus marshalling)",
                    CLI_HINT,
                )
            )
            self.stop()
            return False
        self._set_status(BackendStatus("ready", "portal session active"))
        return True

    def _resolve_session_handle(self, bus: QDBusConnection, reply: QDBusMessage) -> None:
        """Prefer the portal's Response handle; never block startup indefinitely."""
        arguments = reply.arguments()
        if arguments:
            path = str(arguments[0])
            if path.startswith("/org/freedesktop/portal/desktop/request/"):
                self._response_session_handle = None
                self._request_loop = QEventLoop(self)
                slot = b"onCreateSessionResponse(QDBusMessage)"
                connected = bus.connect(
                    PORTAL_SERVICE, path, "org.freedesktop.portal.Request",
                    "Response", "ua{sv}", self, slot,
                )
                if connected:
                    try:
                        QTimer.singleShot(1500, self._request_loop.quit)
                        self._request_loop.exec()
                    finally:
                        bus.disconnect(
                            PORTAL_SERVICE, path, "org.freedesktop.portal.Request",
                            "Response", "ua{sv}", self, slot,
                        )
                self._request_loop = None
                if self._response_session_handle:
                    self._session_handle = self._response_session_handle
                    log.info("CreateSession handle source=response path=%s", self._session_handle)
                    return
        log.info("CreateSession handle source=computed path=%s", self._session_handle)

    @Slot(QDBusMessage)
    def onCreateSessionResponse(self, message: QDBusMessage) -> None:
        args = message.arguments()
        if len(args) >= 2 and args[0] == 0:
            results = args[1]
            if isinstance(results, QDBusArgument):
                results = results.asVariant()
            if isinstance(results, dict):
                handle = results.get("session_handle")
                if handle is not None and callable(getattr(handle, "value", None)):
                    handle = handle.value()
                if handle is not None:
                    path = str(handle)
                    if path.startswith("/org/freedesktop/portal/desktop/session/"):
                        self._response_session_handle = path
        if self._request_loop is not None:
            self._request_loop.quit()

    def _connect_signal(self, bus: QDBusConnection, name: str, signature: str) -> bool:
        for signal_signature in ("osta{sv}", ""):
            for slot in (signature.encode(), QT_SLOT(signature).encode()):
                try:
                    result = bus.connect(
                        PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, name,
                        signal_signature, self, slot,
                    )
                    if result:
                        self._connected_slots[name] = (signal_signature, slot)
                        return True
                    error = bus.lastError()
                    log.info(
                        "portal connect %s signature=%r slot=%r result=%s error=%s: %s",
                        name, signal_signature, slot, result,
                        error.name(), error.message(),
                    )
                except Exception as exc:
                    error = bus.lastError()
                    log.info(
                        "portal connect %s signature=%r slot=%r result=exception error=%s: %s (%s)",
                        name, signal_signature, slot, error.name(), error.message(),
                        type(exc).__name__,
                    )
        return False

    def _bind_shortcuts(self, iface: QDBusInterface) -> bool:
        """Build the a(sa{sv}) shortcuts argument; False on any trouble."""
        try:
            entries = [
                (TOGGLE_ID, self.tr("Toggle dictation"), self._toggle_trigger),
                (PTT_ID, self.tr("Push to talk"), self._ptt_trigger),
                (LANGUAGE_ID, self.tr("Switch dictation language"), self._language_trigger),
                (
                    TOGGLE_ALT_ID,
                    self.tr("Record with the other proofreading choice"),
                    self._toggle_alt_trigger,
                ),
            ]
            shortcuts = QDBusArgument()
            shortcuts.beginArray(QMetaType.Type.UnknownType.value)
            for shortcut_id, description, trigger in entries:
                shortcuts.beginStructure()
                shortcuts.add(shortcut_id)  # type: ignore[attr-defined]
                shortcuts.beginMap(
                    QMetaType.Type.QString.value, QMetaType.Type.QVariant.value
                )
                for key, value in (
                    ("description", description),
                    ("preferred_trigger", trigger),
                ):
                    shortcuts.beginMapEntry()
                    shortcuts.add(key)  # type: ignore[attr-defined]
                    shortcuts.add(value)  # type: ignore[attr-defined]
                    shortcuts.endMapEntry()
                shortcuts.endMap()
                shortcuts.endStructure()
            shortcuts.endArray()

            assert self._session_handle is not None  # set in _start()
            reply = iface.call(
                "BindShortcuts",
                QDBusObjectPath(self._session_handle),
                shortcuts,
                "",  # parent window
                {"handle_token": "viska_bind"},
            )
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                log.warning("BindShortcuts error: %s", reply.errorMessage())
                return False
            return True
        except Exception as exc:
            log.warning("BindShortcuts marshalling failed: %s", exc)
            return False

    def stop(self) -> None:
        if self._bus is not None:
            for name, (signature, slot) in self._connected_slots.items():
                with contextlib.suppress(Exception):
                    self._bus.disconnect(
                        PORTAL_SERVICE, PORTAL_PATH, PORTAL_IFACE, name,
                        signature, self, slot,
                    )
            self._bus = None
        self._connected_slots.clear()
        self._session_handle = None

    # Portal signal payload: (session_handle o, shortcut_id s, timestamp t, options a{sv})
    @Slot(QDBusMessage)
    def onActivated(self, message: QDBusMessage) -> None:
        args: list[Any] = message.arguments()
        shortcut_id = str(args[1]) if len(args) > 1 else ""
        if shortcut_id == TOGGLE_ID:
            self.toggleRequested.emit()
        elif shortcut_id == PTT_ID:
            self.pttPressed.emit()
        elif shortcut_id == LANGUAGE_ID:
            self.languageRequested.emit()
        elif shortcut_id == TOGGLE_ALT_ID:
            self.toggleAltRequested.emit()

    @Slot(QDBusMessage)
    def onDeactivated(self, message: QDBusMessage) -> None:
        args: list[Any] = message.arguments()
        shortcut_id = str(args[1]) if len(args) > 1 else ""
        if shortcut_id == PTT_ID:
            self.pttReleased.emit()


def prefers_portal() -> bool:
    """Portal first on Wayland; X11 grabs are more reliable there."""
    return session_type() == "wayland" or bool(os.environ.get("VISKA_FORCE_PORTAL"))
