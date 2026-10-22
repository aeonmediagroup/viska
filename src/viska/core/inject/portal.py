"""XDG RemoteDesktop keyboard portal: explicit consent, then keysym paste."""

from __future__ import annotations

import logging
import sys
from typing import Any

from PySide6.QtCore import QMetaType, QObject, QTimer, Signal, Slot
from PySide6.QtDBus import (
    QDBus,
    QDBusArgument,
    QDBusConnection,
    QDBusInterface,
    QDBusMessage,
    QDBusObjectPath,
    QDBusVariant,
)

from viska.core.hotkeys.base import session_type
from viska.core.inject.backends import prepare_clipboard_for_paste
from viska.core.inject.base import InjectorBackend
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus

SERVICE = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.RemoteDesktop"
REQUEST_IFACE = "org.freedesktop.portal.Request"
SESSION_IFACE = "org.freedesktop.portal.Session"
HINT = "Click “Allow automatic paste” and approve the request."
log = logging.getLogger("viska.inject.portal")


def _unwrap(value: Any) -> Any:
    if isinstance(value, QDBusArgument):
        value = value.asVariant()
    if isinstance(value, QDBusVariant):
        value = value.variant()
    return value


class PortalRemoteDesktopBackend(QObject, InjectorBackend):
    id = "portal-remote-desktop"
    name = "Remote Desktop portal"
    statusChanged = Signal()

    def __init__(self, settings: SettingsService | None = None) -> None:
        QObject.__init__(self)
        InjectorBackend.__init__(self)
        self._settings = settings
        self._bus: QDBusConnection | None = None
        self._session: str | None = None
        self._version = 0
        self._step = ""
        self._request_path = ""
        self._request_signature = ""
        self._step_handle = ""
        self._closed_signature = ""
        self._replied_in_call = False
        self._token_number = 0
        self._declined = False
        self._pending = False
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._failed)

    @property
    def portalState(self) -> str:
        return "pending" if self._pending else self.status.state

    def _set_status(self, status: BackendStatus) -> None:
        if status != self.status:
            self.status = status
            self.statusChanged.emit()

    def probe(self) -> BackendStatus:
        if not sys.platform.startswith("linux") or session_type() != "wayland":
            return BackendStatus("unavailable", "not offered by this desktop")
        try:
            bus = QDBusConnection.sessionBus()
            iface = QDBusInterface(SERVICE, PATH, IFACE, bus)
            if not bus.isConnected() or not iface.isValid():
                return BackendStatus("unavailable", "not offered by this desktop")
            devices = _unwrap(iface.property("AvailableDeviceTypes"))
            if not isinstance(devices, int) or not devices & 1:
                return BackendStatus("unavailable", "not offered by this desktop")
            self._version = int(_unwrap(iface.property("version")) or 0)
            self._bus = bus
        except Exception:
            return BackendStatus("unavailable", "not offered by this desktop")
        if self._session:
            return BackendStatus("ready", "allowed")
        detail = "the request was declined" if self._declined else "not allowed yet"
        return BackendStatus("setup", detail, HINT)

    def refresh(self, now: float | None = None, cooldown: float = 10.0) -> None:
        if self._pending:
            return
        super().refresh(now, cooldown)

    def start(self) -> bool:
        """Begin the request without waiting for portal approval or stealing focus here."""
        if self._pending or self._session:
            return False
        self._set_status(self.probe())
        if self.status.state == "unavailable" or self._bus is None:
            return False
        self._pending = True
        self.statusChanged.emit()
        return self._call_step("CreateSession", {"session_handle_token": self._next_token()})

    def resume_if_saved(self) -> None:
        if self._settings is not None and self._settings.portal_restore_token_value():
            self.start()

    def _next_token(self) -> str:
        self._token_number += 1
        return f"viska_remote_{self._token_number}"

    @staticmethod
    def _options(options: dict[str, Any]) -> QDBusArgument:
        """Explicit a{sv}: the portal methods reject a plain a{ss} map."""
        result = QDBusArgument()
        result.beginMap(QMetaType.Type.QString.value, QMetaType.Type.QVariant.value)
        for key, value in options.items():
            result.beginMapEntry()
            result << key
            result << QDBusVariant(value)
            result.endMapEntry()
        result.endMap()
        return result

    def _call_step(self, method: str, options: dict[str, Any], session: str = "") -> bool:
        bus = self._bus
        if bus is None:
            self._failed()
            return False
        token = self._next_token()
        sender = bus.baseService().removeprefix(":").replace(".", "_")
        path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        slot = b"onResponse(QDBusMessage)"
        signature = ""
        for candidate in ("ua{sv}", ""):
            if bus.connect(SERVICE, path, REQUEST_IFACE, "Response", candidate, self, slot):
                signature = candidate
                break
        else:
            self._failed()
            return False
        self._request_path, self._request_signature, self._step = path, signature, method
        self._step_handle = session
        self._replied_in_call = False
        options["handle_token"] = token
        args: list[Any] = (
            [self._options(options)]
            if method == "CreateSession"
            else [QDBusObjectPath(session), self._options(options)]
        )
        if method == "Start":
            args.insert(1, "")
        try:
            message = QDBusMessage.createMethodCall(SERVICE, PATH, IFACE, method)
            message.setArguments(args)
            reply = bus.call(message, QDBus.CallMode.Block, 1500)
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                self._failed()
                return False
            returned = str(reply.arguments()[0]) if reply.arguments() else ""
            if returned != path and self._request_path:
                # A portal may return another Request path (e.g. sender remapping).
                # Subscribe to the actual path as well before awaiting consent.
                bus.disconnect(SERVICE, path, REQUEST_IFACE, "Response", signature, self, slot)
                if not returned.startswith(
                    "/org/freedesktop/portal/desktop/request/"
                ) or not bus.connect(
                    SERVICE, returned, REQUEST_IFACE, "Response", signature, self, slot
                ):
                    self._failed()
                    return False
                self._request_path = returned
            if self._request_path:
                self._timeout.start(120_000 if method == "Start" else 15_000)
            return self._replied_in_call or bool(self._request_path)
        except Exception:
            self._failed()
            return False

    def _disconnect_request(self) -> None:
        self._timeout.stop()
        if self._bus is not None and self._request_path:
            self._bus.disconnect(
                SERVICE,
                self._request_path,
                REQUEST_IFACE,
                "Response",
                self._request_signature,
                self,
                b"onResponse(QDBusMessage)",
            )
        self._request_path = ""
        self._step_handle = ""

    @Slot(QDBusMessage)
    def onResponse(self, message: QDBusMessage) -> None:
        if not self._request_path:
            return
        step = self._step
        self._replied_in_call = True
        session = self._step_handle
        self._disconnect_request()
        args = message.arguments()
        code = int(args[0]) if args else 2
        results = _unwrap(args[1]) if len(args) > 1 else {}
        if code != 0 or not isinstance(results, dict):
            self._failed(declined=code == 1)
            return
        if step == "CreateSession":
            handle = str(_unwrap(results.get("session_handle", "")))
            if not handle.startswith("/org/freedesktop/portal/desktop/session/"):
                self._failed()
                return
            self._session = handle
            if self._bus is None:
                self._failed()
                return
            self._closed_signature = ""
            for candidate in ("a{sv}", ""):
                if self._bus.connect(
                    SERVICE,
                    handle,
                    SESSION_IFACE,
                    "Closed",
                    candidate,
                    self,
                    b"onClosed(QDBusMessage)",
                ):
                    self._closed_signature = candidate
                    break
            else:
                self._failed()
                return
            options: dict[str, Any] = {"types": 1}
            if self._version >= 2:
                options["persist_mode"] = 2
                token = self._settings.portal_restore_token_value() if self._settings else ""
                if token:
                    options["restore_token"] = token
            self._call_step("SelectDevices", options, handle)
        elif step == "SelectDevices":
            if self._session != session:
                return
            self._call_step("Start", {}, session)
        elif step == "Start":
            if self._session != session:
                return
            devices = _unwrap(results.get("devices", 0))
            if not isinstance(devices, int) or not devices & 1:
                self._failed()
                return
            token = _unwrap(results.get("restore_token", ""))
            if self._settings is not None and isinstance(token, str) and self._version >= 2:
                try:
                    self._settings.set_portal_restore_token(token)
                except OSError:
                    log.warning("Could not persist RemoteDesktop portal permission")
            self._pending = False
            self._declined = False
            self._set_status(BackendStatus("ready", "allowed"))
            self.statusChanged.emit()

    @Slot(QDBusMessage)
    def onClosed(self, message: QDBusMessage) -> None:
        if self._session and message.path() != self._session:
            return
        if self._session:
            self._drop_session()
            self._pending = False
            self._set_status(BackendStatus("setup", "not allowed yet", HINT))
            self.statusChanged.emit()

    def _drop_session(self) -> None:
        if self._bus is not None and self._session:
            self._bus.disconnect(
                SERVICE,
                self._session,
                SESSION_IFACE,
                "Closed",
                self._closed_signature,
                self,
                b"onClosed(QDBusMessage)",
            )
        self._session = None

    def _failed(self, declined: bool = False) -> None:
        self._disconnect_request()
        self._drop_session()
        self._pending = False
        self._declined = declined
        self._set_status(
            BackendStatus(
                "setup", "the request was declined" if declined else "not allowed yet", HINT
            )
        )
        self.statusChanged.emit()

    def inject(self, text: str) -> bool:
        return prepare_clipboard_for_paste(text) and self.inject_prepared(text)

    def inject_prepared(self, text: str) -> bool:
        del text
        if not self._session or not self._bus:
            return False
        session = self._session
        for keysym, state in ((0xFFE3, 1), (0x0076, 1), (0x0076, 0), (0xFFE3, 0)):
            msg = QDBusMessage.createMethodCall(SERVICE, PATH, IFACE, "NotifyKeyboardKeysym")
            msg.setArguments([QDBusObjectPath(session), self._options({}), keysym, state])
            try:
                reply = self._bus.call(msg, QDBus.CallMode.Block, 500)
                if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                    return False
            except Exception:
                return False
        return True

    def should_demote_on_failure(self) -> bool:
        return False
