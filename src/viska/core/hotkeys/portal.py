"""XDG GlobalShortcuts portal backend with typed D-Bus messages and Qt signal delivery."""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from collections import deque
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend, session_type

log = logging.getLogger("viska.hotkeys.portal")

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_IFACE = "org.freedesktop.portal.GlobalShortcuts"
REQUEST_IFACE = "org.freedesktop.portal.Request"

TOGGLE_ID = "toggle-dictation"
PTT_ID = "push-to-talk"
LANGUAGE_ID = "switch-language"
TOGGLE_ALT_ID = "toggle-dictation-alt"

CLI_HINT = "Bind a system shortcut to `viska --toggle` as a fallback."


def _dbus() -> tuple[Any, Any, Any, Any]:
    # jeepney is a Linux-only dependency; other platforms must still import the backend.
    from jeepney import DBusAddress, HeaderFields, MatchRule, new_method_call
    from jeepney.io.blocking import open_dbus_connection, unwrap_msg

    return DBusAddress, HeaderFields, MatchRule, (new_method_call, open_dbus_connection, unwrap_msg)


class PortalHotkeyBackend(HotkeyBackend):
    id = "portal"
    name = "XDG GlobalShortcuts portal"
    capabilities = Capability.TOGGLE | Capability.PUSH_TO_TALK
    _event = Signal(object)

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
        self._bus: Any = None
        self._listener: Any = None
        self._listener_thread: threading.Thread | None = None
        self._stop_listener = threading.Event()
        self._generation = 0
        self._event.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def probe(self) -> BackendStatus:
        try:
            address, _, _, helpers = _dbus()
            new_call, open_connection, unwrap = helpers
            bus = self._bus or open_connection()
            try:
                msg = new_call(
                    address(PORTAL_PATH, PORTAL_SERVICE, "org.freedesktop.DBus.Properties"),
                    "Get", "ss", (PORTAL_IFACE, "version"),
                )
                (signature, version), = unwrap(bus.send_and_get_reply(msg, timeout=1.5))
                if signature != "u" or not version:
                    raise ValueError("invalid portal version")
                status = BackendStatus("ready", f"portal v{version}")
            finally:
                if bus is not self._bus:
                    bus.close()
        except Exception:
            status = BackendStatus(
                "unavailable", "GlobalShortcuts portal not provided",
                "Plasma 6 or GNOME 48+ provide it; otherwise " + CLI_HINT,
            )
        self._set_status(status)
        return status

    def start(self) -> bool:
        """Never raise: failure leaves the system-shortcut fallback available."""
        self.stop()
        try:
            if not self.probe().usable:
                return False
            self._start()
            self._set_status(BackendStatus("ready", "portal session active"))
            return True
        except Exception as exc:
            log.warning("portal backend failed to start: %s", type(exc).__name__)
            self.stop()
            self._set_status(BackendStatus("unavailable", f"portal error: {exc}", CLI_HINT))
            return False

    def _call(self, method: str, signature: str, body: tuple[Any, ...]) -> tuple[Any, ...]:
        address, _, _, helpers = _dbus()
        new_call, _, unwrap = helpers
        message = new_call(address(PORTAL_PATH, PORTAL_SERVICE, PORTAL_IFACE), method,
                           signature, body)
        return unwrap(self._bus.send_and_get_reply(message, timeout=15))

    def _request(
        self, method: str, signature: str, args: tuple[Any, ...], token: str
    ) -> dict[str, Any]:
        _, fields, match_rule, _ = _dbus()
        expected = (
            f"{PORTAL_PATH}/request/"
            f"{self._bus.unique_name.removeprefix(':').replace('.', '_')}/{token}"
        )
        rule = match_rule(type="signal", interface=REQUEST_IFACE,
                          member="Response", path_namespace=f"{PORTAL_PATH}/request")
        queue: deque[Any] = deque()
        handle = self._bus.filter(rule, queue=queue)
        try:
            self._bus.bus_proxy.AddMatch(rule)
            options = dict(args[-1])
            options["handle_token"] = ("s", token)
            (returned,) = self._call(method, signature, (*args[:-1], options))
            if not isinstance(returned, str) or not returned.startswith(f"{PORTAL_PATH}/request/"):
                raise ValueError("invalid portal request path")
            deadline = time.monotonic() + 15
            while True:
                try:
                    response = self._bus.recv_until_filtered(
                        queue, timeout=min(0.2, max(0, deadline - time.monotonic()))
                    )
                except TimeoutError:
                    response = None
                if response is not None and response.header.fields.get(fields.path) in (
                    expected, returned
                ):
                    code, results = response.body
                    if code:
                        raise ValueError(f"{method} permission was denied")
                    return results
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"{method} portal response timed out")
        finally:
            handle.close()
            with contextlib.suppress(Exception):
                self._bus.bus_proxy.RemoveMatch(rule)

    def _start(self) -> None:
        _, _, match_rule, helpers = _dbus()
        _, open_connection, _ = helpers
        self._bus = open_connection()
        token = f"viska_hotkeys_{self._generation}"
        result = self._request("CreateSession", "a{sv}",
                               ({"session_handle_token": ("s", token)},),
                               f"viska_req_{self._generation}")
        session = result.get("session_handle")
        if isinstance(session, tuple):
            session = session[1]
        if not isinstance(session, str) or not session.startswith(f"{PORTAL_PATH}/session/"):
            raise ValueError("invalid GlobalShortcuts session handle")
        self._session_handle = session

        # A separate connection owns the signal socket so the blocking request calls
        # cannot consume activation signals or block the listener thread.
        listener = open_connection()
        self._listener = listener
        rules = [match_rule(type="signal", path=PORTAL_PATH, interface=PORTAL_IFACE,
                            member=member) for member in ("Activated", "Deactivated")]
        for rule in rules:
            listener.bus_proxy.AddMatch(rule)
        stop_event = threading.Event()
        self._stop_listener = stop_event
        generation = self._generation
        self._listener_thread = threading.Thread(
            target=self._listen, args=(listener, generation, stop_event), daemon=True,
            name="viska-global-shortcuts",
        )
        self._listener_thread.start()

        shortcuts = [
            (TOGGLE_ID, self.tr("Toggle dictation"), self._toggle_trigger),
            (PTT_ID, self.tr("Push to talk"), self._ptt_trigger),
            (LANGUAGE_ID, self.tr("Switch dictation language"), self._language_trigger),
            (TOGGLE_ALT_ID, self.tr("Record with the other proofreading choice"),
             self._toggle_alt_trigger),
        ]
        entries = [(identifier, {"description": ("s", description),
                                 "preferred_trigger": ("s", trigger)})
                   for identifier, description, trigger in shortcuts]
        self._request("BindShortcuts", "oa(sa{sv})sa{sv}",
                      (session, entries, "", {}), f"viska_bind_{generation}")

    def _listen(self, bus: Any, generation: int, stop_event: threading.Event) -> None:
        try:
            _, fields, match_rule, _ = _dbus()
            rule = match_rule(type="signal", path=PORTAL_PATH, interface=PORTAL_IFACE)
            with bus.filter(rule, queue=deque()) as queue:
                while not stop_event.is_set():
                    try:
                        message = bus.recv_until_filtered(queue, timeout=0.2)
                    except TimeoutError:
                        continue
                    member = message.header.fields.get(fields.member)
                    if (
                        member in ("Activated", "Deactivated")
                        and len(message.body) >= 2
                        and message.body[0] == self._session_handle
                    ):
                        self._event.emit((generation, member, message.body[1]))
        except Exception as exc:
            if not stop_event.is_set():
                log.warning("GlobalShortcuts listener stopped: %s: %s", type(exc).__name__, exc)
                self._event.emit((generation, "Failed", ""))
        finally:
            bus.close()

    @Slot(object)
    def _deliver(self, event: tuple[int, str, str]) -> None:
        generation, member, shortcut_id = event
        if generation != self._generation or not self._session_handle:
            return
        if member == "Failed":
            self.stop()
            self._set_status(
                BackendStatus("unavailable", "portal signal listener stopped", CLI_HINT)
            )
        elif member == "Activated":
            if shortcut_id == TOGGLE_ID:
                self.toggleRequested.emit()
            elif shortcut_id == PTT_ID:
                self.pttPressed.emit()
            elif shortcut_id == LANGUAGE_ID:
                self.languageRequested.emit()
            elif shortcut_id == TOGGLE_ALT_ID:
                self.toggleAltRequested.emit()
        elif member == "Deactivated" and shortcut_id == PTT_ID:
            self.pttReleased.emit()

    def stop(self) -> None:
        self._generation += 1
        self._stop_listener.set()
        if self._listener_thread is not None:
            self._listener_thread.join(timeout=0.5)
            self._listener_thread = None
        self._listener = None
        if self._bus is not None:
            self._bus.close()
            self._bus = None
        self._session_handle = None


def prefers_portal() -> bool:
    """Portal first on Wayland; X11 grabs are more reliable there."""
    return session_type() == "wayland" or bool(os.environ.get("VISKA_FORCE_PORTAL"))
