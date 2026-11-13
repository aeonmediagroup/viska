"""XDG RemoteDesktop keyboard portal with an explicitly typed jeepney transport."""

from __future__ import annotations

import contextlib
import logging
import sys
import threading
import time
from collections import deque
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

from viska.core.hotkeys.base import session_type
from viska.core.inject import modifier_guard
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


def _dbus() -> tuple[Any, Any, Any, Any]:
    # Import lazily: macOS and Windows never install the Linux-only dependency.
    from jeepney import DBusAddress, HeaderFields, MatchRule, new_method_call
    from jeepney.io.blocking import open_dbus_connection, unwrap_msg

    return (
        DBusAddress,
        MatchRule,
        new_method_call,
        (open_dbus_connection, unwrap_msg, HeaderFields.path),
    )


class PortalRemoteDesktopBackend(QObject, InjectorBackend):
    id = "portal-remote-desktop"
    name = "Remote Desktop portal"
    statusChanged = Signal()
    _finished = Signal(object)

    def __init__(self, settings: SettingsService | None = None) -> None:
        QObject.__init__(self)
        InjectorBackend.__init__(self)
        self._settings = settings
        self._bus: Any = None
        self._lock = threading.RLock()
        self._closed_queue: deque[Any] = deque()
        self._closed_filter: Any = None
        self._closed_rule: Any = None
        self._session: str | None = None
        self._version = 0
        self._token_number = 0
        self._declined = False
        self._pending = False
        self._keysym_rejected = False
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    @property
    def portalState(self) -> str:
        return "pending" if self._pending else self.status.state

    def _set_status(self, status: BackendStatus) -> None:
        if status != self.status:
            self.status = status
            self.statusChanged.emit()

    def _call(
        self,
        interface: str,
        method: str,
        signature: str = "",
        body: tuple[Any, ...] = (),
        *,
        timeout: float = 1.5,
    ) -> tuple[Any, ...]:
        address, _, new_call, helpers = _dbus()
        _, unwrap, _ = helpers
        message = new_call(address(PATH, SERVICE, interface), method, signature, body)
        # The connection is shared by the Qt thread (probe/paste) and the worker.
        with self._lock:
            return unwrap(self._bus.send_and_get_reply(message, timeout=timeout))

    def _drain_closed(self) -> None:
        with self._lock:
            if self._bus is None or self._closed_filter is None:
                return
            # receive(timeout=0) dispatches already-buffered bus signals to filters.
            while True:
                try:
                    self._bus.recv_messages(timeout=0)
                except TimeoutError:
                    break
            closed = bool(self._closed_queue)
            self._closed_queue.clear()
            if closed:
                self._drop_session()
                self._pending = False
                self._set_status(BackendStatus("setup", "not allowed yet", HINT))

    def _drop_session(self) -> None:
        if self._closed_filter is not None:
            self._closed_filter.close()
            with contextlib.suppress(Exception):
                self._bus.bus_proxy.RemoveMatch(self._closed_rule)
            self._closed_filter = None
            self._closed_rule = None
        self._closed_queue.clear()
        self._session = None

    def probe(self) -> BackendStatus:
        if not sys.platform.startswith("linux") or session_type() != "wayland":
            return BackendStatus("unavailable", "not offered by this desktop")
        try:
            if self._bus is None:
                _, _, _, helpers = _dbus()
                connection, _, _ = helpers
                self._bus = connection()
            self._drain_closed()
            if self._session:
                return BackendStatus("ready", "allowed")
            address, _, new_call, helpers = _dbus()
            _, unwrap, _ = helpers
            for name in ("AvailableDeviceTypes", "version"):
                message = new_call(
                    address(PATH, SERVICE, "org.freedesktop.DBus.Properties"),
                    "Get",
                    "ss",
                    (IFACE, name),
                )
                with self._lock:
                    result = unwrap(self._bus.send_and_get_reply(message, timeout=1.5))
                signature, value = result[0]
                if signature != "u":
                    raise ValueError("invalid portal property type")
                if name == "AvailableDeviceTypes":
                    if not value & 1:
                        return BackendStatus("unavailable", "not offered by this desktop")
                else:
                    self._version = value
        except Exception:
            return BackendStatus("unavailable", "not offered by this desktop")
        detail = "the request was declined" if self._declined else "not allowed yet"
        return BackendStatus("setup", detail, HINT)

    def refresh(self, now: float | None = None, cooldown: float = 10.0) -> None:
        if not self._pending:
            super().refresh(now, cooldown)

    def start(self) -> bool:
        if self._pending or self._session:
            return False
        self._set_status(self.probe())
        if self.status.state == "unavailable":
            return False
        self._pending = True
        self.statusChanged.emit()
        restore = self._settings.portal_restore_token_value() if self._settings else ""
        threading.Thread(
            target=self._run_flow, args=(restore,), daemon=True, name="viska-remote-desktop"
        ).start()
        return True

    def resume_if_saved(self) -> None:
        if self._settings is not None and self._settings.portal_restore_token_value():
            self.start()

    def _request(
        self, method: str, signature: str, args: tuple[Any, ...], timeout: float
    ) -> dict[str, Any]:
        address, rule_class, new_call, helpers = _dbus()
        _, unwrap, _ = helpers
        with self._lock:
            self._token_number += 1
            token = f"viska_remote_{self._token_number}"
            sender = self._bus.unique_name.removeprefix(":").replace(".", "_")
            expected = f"{PATH}/request/{sender}/{token}"
            options = dict(args[-1])
            options["handle_token"] = ("s", token)
            args = (*args[:-1], options)
            rule = rule_class(
                type="signal",
                interface=REQUEST_IFACE,
                member="Response",
                path_namespace=f"{PATH}/request",
            )
            handle = self._bus.filter(rule, queue=deque())
            try:
                self._bus.bus_proxy.AddMatch(rule)
            except Exception:
                handle.close()
                raise
        try:
            msg = new_call(address(PATH, SERVICE, IFACE), method, signature, args)
            with self._lock:
                reply = unwrap(self._bus.send_and_get_reply(msg, timeout=15))
            returned = reply[0]
            if not isinstance(returned, str) or not returned.startswith(f"{PATH}/request/"):
                raise ValueError("invalid portal request path")
            deadline = time.monotonic() + timeout
            while True:
                with self._lock:
                    # recv_until_filtered must hold the lock, since it reads the socket.
                    # Its short timeout allows UI-side probe/paste to acquire the lock.
                    try:
                        response = self._bus.recv_until_filtered(
                            handle.queue, timeout=min(0.2, max(0, deadline - time.monotonic()))
                        )
                    except TimeoutError:
                        response = None
                if response is not None and response.header.fields.get(helpers[2]) in (
                    expected, returned
                ):
                    code, results = response.body
                    if code != 0:
                        raise _RequestFailure(code == 1)
                    return results
                if time.monotonic() >= deadline:
                    raise TimeoutError("portal response timed out")
        finally:
            with self._lock:
                handle.close()
                with contextlib.suppress(Exception):
                    self._bus.bus_proxy.RemoveMatch(rule)

    def _run_flow(self, restore: str) -> None:
        try:
            with self._lock:
                self._token_number += 1
                session_token = f"viska_remote_{self._token_number}"
            created = self._request(
                "CreateSession", "a{sv}", ({"session_handle_token": ("s", session_token)},), 15
            )
            session = created["session_handle"]
            if isinstance(session, tuple):
                session = session[1]
            if not isinstance(session, str) or not session.startswith(f"{PATH}/session/"):
                raise ValueError("invalid portal session")
            options: dict[str, tuple[str, Any]] = {"types": ("u", 1)}
            if self._version >= 2:
                options["persist_mode"] = ("u", 2)
                if restore:
                    options["restore_token"] = ("s", restore)
            self._request("SelectDevices", "oa{sv}", (session, options), 15)
            started = self._request("Start", "osa{sv}", (session, "", {}), 120)
            devices = started.get("devices", 0)
            if isinstance(devices, tuple):
                devices = devices[1]
            if not isinstance(devices, int) or not devices & 1:
                raise ValueError("no keyboard permission")
            token = started.get("restore_token", "")
            if isinstance(token, tuple):
                token = token[1]
            self._finished.emit((session, token if isinstance(token, str) else "", False))
        except _RequestFailure as exc:
            self._finished.emit((None, "", exc.declined))
        except Exception as exc:
            log.warning("RemoteDesktop portal request failed: %s", type(exc).__name__)
            self._finished.emit((None, "", False))

    @Slot(object)
    def _on_finished(self, result: tuple[str | None, str, bool]) -> None:
        session, token, declined = result
        self._pending = False
        self._declined = declined
        if session:
            _, rule_class, _, _ = _dbus()
            rule = rule_class(type="signal", path=session, interface=SESSION_IFACE, member="Closed")
            with self._lock:
                self._closed_filter = self._bus.filter(rule, queue=self._closed_queue)
                self._closed_rule = rule
                self._bus.bus_proxy.AddMatch(rule)
                self._session = session
            if self._settings is not None and self._version >= 2 and token:
                try:
                    self._settings.set_portal_restore_token(token)
                except OSError:
                    log.warning("Could not persist RemoteDesktop portal permission")
            self._set_status(BackendStatus("ready", "allowed"))
        else:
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
        self._drain_closed()
        if not self._session or self._bus is None:
            return False
        session = self._session
        with self._lock:
            if self._send_chord(session, "NotifyKeyboardKeysym", (0xFFE3, 0x0076)):
                return True
            # A portal that rejects keysyms before anything was pressed still
            # accepts evdev keycodes (KEY_LEFTCTRL, KEY_V); V sits on the same
            # key in the layouts Viska targets.
            if self._keysym_rejected:
                return self._send_chord(session, "NotifyKeyboardKeycode", (29, 47))
        return False

    def press_enter(self) -> bool:
        self._drain_closed()
        if not self._session or self._bus is None:
            return False
        modifier_guard.wait_for_modifiers_released()
        with self._lock:
            method = "NotifyKeyboardKeycode" if self._keysym_rejected else "NotifyKeyboardKeysym"
            key = 28 if self._keysym_rejected else 0xFF0D
            session = self._session
            try:
                self._call(IFACE, method, "oa{sv}iu", (session, {}, key, 1), timeout=0.5)
            except Exception:
                if method != "NotifyKeyboardKeysym":
                    return False
                self._keysym_rejected = True
                return self.press_enter()
            try:
                self._call(IFACE, method, "oa{sv}iu", (session, {}, key, 0), timeout=0.5)
                return True
            except Exception:
                with contextlib.suppress(Exception):
                    self._call(IFACE, method, "oa{sv}iu", (session, {}, key, 0), timeout=0.5)
                return False

    def _send_chord(self, session: str, method: str, keys: tuple[int, int]) -> bool:
        """Press and release Ctrl+V; release anything pressed if a step fails."""
        ctrl, v = keys
        pressed: list[int] = []
        self._keysym_rejected = False
        for key, state in ((ctrl, 1), (v, 1), (v, 0), (ctrl, 0)):
            try:
                self._call(IFACE, method, "oa{sv}iu", (session, {}, key, state), timeout=0.5)
            except Exception:
                self._keysym_rejected = method == "NotifyKeyboardKeysym" and not pressed
                for held in reversed(pressed):
                    with contextlib.suppress(Exception):
                        self._call(IFACE, method, "oa{sv}iu", (session, {}, held, 0), timeout=0.5)
                return False
            if state == 1:
                pressed.append(key)
            else:
                pressed.remove(key)
        return True

    def should_demote_on_failure(self) -> bool:
        return False


class _RequestFailure(Exception):
    def __init__(self, declined: bool) -> None:
        self.declined = declined
