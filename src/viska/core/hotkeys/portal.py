"""XDG GlobalShortcuts portal: one D-Bus connection per worker-owned session."""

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
SESSION_IFACE = "org.freedesktop.portal.Session"
TOGGLE_ID = "toggle-dictation"
PTT_ID = "push-to-talk"
LANGUAGE_ID = "switch-language"
TOGGLE_ALT_ID = "toggle-dictation-alt"
TRANSLATE_ID = "translate"
COMMAND_ID = "command"
CLI_HINT = "Bind a system shortcut to `viska --toggle` as a fallback."


def _dbus() -> tuple[Any, Any, Any, Any]:
    # The dependency is Linux-only: do not import it on macOS/Windows at module load.
    from jeepney import DBusAddress, HeaderFields, MatchRule, new_method_call
    from jeepney.io.blocking import open_dbus_connection, unwrap_msg

    return DBusAddress, HeaderFields, MatchRule, (new_method_call, open_dbus_connection, unwrap_msg)


class _Stopped(Exception):
    """A portal worker was cancelled while waiting for a response."""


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
        translate_trigger: str = "",
        command_trigger: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._toggle_trigger = toggle_trigger
        self._ptt_trigger = ptt_trigger
        self._language_trigger = language_trigger
        self._toggle_alt_trigger = toggle_alt_trigger
        self._translate_trigger = translate_trigger
        self._command_trigger = command_trigger
        self._session_handle: str | None = None
        self._listener_thread: threading.Thread | None = None
        self._stop_listener = threading.Event()
        self._generation = 0
        # True once the desktop answered the version probe: the portal
        # exists even if a later approval was declined or failed.
        self.offered = False
        self._event.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def probe(self) -> BackendStatus:
        try:
            address, _, _, helpers = _dbus()
            new_call, open_connection, unwrap = helpers
            # An availability check, not the session connection. Close it immediately.
            bus = open_connection()
            try:
                msg = new_call(
                    address(PORTAL_PATH, PORTAL_SERVICE, "org.freedesktop.DBus.Properties"),
                    "Get", "ss", (PORTAL_IFACE, "version"),
                )
                (signature, version), = unwrap(bus.send_and_get_reply(msg, timeout=1.5))
                if signature != "u" or not version:
                    raise ValueError("invalid portal version")
                status = BackendStatus("ready", f"portal v{version}")
                self.offered = True
            finally:
                bus.close()
        except Exception:
            status = BackendStatus(
                "unavailable", "GlobalShortcuts portal not provided",
                "Plasma 6 or GNOME 48+ provide it; otherwise " + CLI_HINT,
            )
        self._set_status(status)
        return status

    def start(self) -> bool:
        """Return promptly; first-use approval continues without blocking Qt."""
        self.stop()
        if not self.probe().usable:
            return False
        shortcuts = [
            (TOGGLE_ID, self.tr("Toggle dictation"), self._toggle_trigger),
            (PTT_ID, self.tr("Push to talk"), self._ptt_trigger),
            (LANGUAGE_ID, self.tr("Switch dictation language"), self._language_trigger),
            (TOGGLE_ALT_ID, self.tr("Record with the other proofreading choice"),
             self._toggle_alt_trigger),
        ]
        if self._translate_trigger:
            shortcuts.append(
                (TRANSLATE_ID, self.tr("Dictate and translate"), self._translate_trigger)
            )
        if self._command_trigger:
            shortcuts.append(
                (COMMAND_ID, self.tr("Rewrite selection"), self._command_trigger)
            )
        entries = [(identifier, {"description": ("s", description),
                                 "preferred_trigger": ("s", trigger)})
                   for identifier, description, trigger in shortcuts]
        stop_event = threading.Event()
        self._stop_listener = stop_event
        generation = self._generation
        self._set_status(
            BackendStatus("degraded", "waiting for portal shortcut approval", CLI_HINT)
        )
        try:
            thread = threading.Thread(
                target=self._run, args=(generation, stop_event, entries),
                daemon=True, name="viska-global-shortcuts",
            )
            self._listener_thread = thread
            thread.start()
            return True
        except Exception as exc:
            self.stop()
            self._set_status(BackendStatus("unavailable", f"portal error: {exc}", CLI_HINT))
            return False

    @staticmethod
    def _call(bus: Any, method: str, signature: str, body: tuple[Any, ...]) -> tuple[Any, ...]:
        address, _, _, helpers = _dbus()
        new_call, _, unwrap = helpers
        message = new_call(address(PORTAL_PATH, PORTAL_SERVICE, PORTAL_IFACE),
                           method, signature, body)
        # Portal methods return a Request path promptly; user consent is awaited
        # separately with a cancellable response loop.
        return unwrap(bus.send_and_get_reply(message, timeout=2))

    def _request(
        self, bus: Any, method: str, signature: str, args: tuple[Any, ...],
        token: str, stop_event: threading.Event, timeout: float,
    ) -> dict[str, Any]:
        _, fields, match_rule, _ = _dbus()
        expected = (
            f"{PORTAL_PATH}/request/"
            f"{bus.unique_name.removeprefix(':').replace('.', '_')}/{token}"
        )
        rule = match_rule(type="signal", interface=REQUEST_IFACE,
                          member="Response", path_namespace=f"{PORTAL_PATH}/request")
        queue: deque[Any] = deque()
        handle = bus.filter(rule, queue=queue)
        try:
            bus.bus_proxy.AddMatch(rule)
            options = dict(args[-1])
            options["handle_token"] = ("s", token)
            (returned,) = self._call(bus, method, signature, (*args[:-1], options))
            if not isinstance(returned, str) or not returned.startswith(f"{PORTAL_PATH}/request/"):
                raise ValueError("invalid portal request path")
            deadline = time.monotonic() + timeout
            while not stop_event.is_set():
                try:
                    response = bus.recv_until_filtered(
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
            raise _Stopped
        finally:
            handle.close()
            with contextlib.suppress(Exception):
                bus.bus_proxy.RemoveMatch(rule)

    def _run(self, generation: int, stop_event: threading.Event, entries: list[Any]) -> None:
        bus = None
        try:
            _, fields, match_rule, helpers = _dbus()
            _, open_connection, _ = helpers
            bus = open_connection()
            result = self._request(
                bus, "CreateSession", "a{sv}",
                ({"session_handle_token": ("s", f"viska_hotkeys_{generation}")},),
                f"viska_req_{generation}", stop_event, 15,
            )
            session = result.get("session_handle")
            if isinstance(session, tuple):
                session = session[1]
            if not isinstance(session, str) or not session.startswith(f"{PORTAL_PATH}/session/"):
                raise ValueError("invalid GlobalShortcuts session handle")
            self._event.emit((generation, "Session", session))

            # The portal directs signals to the CreateSession caller's unique name.
            # Never open a second connection or receive on this bus from another thread.
            rule = match_rule(type="signal", path=PORTAL_PATH, interface=PORTAL_IFACE)
            closed_rule = match_rule(type="signal", path=session, interface=SESSION_IFACE,
                                     member="Closed")
            queue: deque[Any] = deque()
            with bus.filter(rule, queue=queue), bus.filter(closed_rule, queue=queue):
                bus.bus_proxy.AddMatch(rule)
                bus.bus_proxy.AddMatch(closed_rule)
                self._request(
                    bus, "BindShortcuts", "oa(sa{sv})sa{sv}", (session, entries, "", {}),
                    f"viska_bind_{generation}", stop_event, 120,
                )
                self._event.emit((generation, "Ready", ""))
                while not stop_event.is_set():
                    try:
                        message = bus.recv_until_filtered(queue, timeout=0.2)
                    except TimeoutError:
                        continue
                    member = message.header.fields.get(fields.member)
                    if message.header.fields.get(fields.path) == session and member == "Closed":
                        raise ValueError("GlobalShortcuts session closed")
                    if (
                        member in ("Activated", "Deactivated")
                        and len(message.body) >= 2
                        and message.body[0] == session
                    ):
                        self._event.emit((generation, member, message.body[1]))
        except _Stopped:
            pass
        except Exception as exc:
            if not stop_event.is_set():
                log.warning("GlobalShortcuts portal failed: %s: %s", type(exc).__name__, exc)
                self._event.emit((generation, "Failed", str(exc)))
        finally:
            if bus is not None:
                bus.close()

    @Slot(object)
    def _deliver(self, event: tuple[int, str, str]) -> None:
        generation, member, value = event
        if generation != self._generation:
            return
        if member == "Session":
            self._session_handle = value
        elif member == "Failed":
            self.stop()
            self._set_status(BackendStatus("unavailable", f"portal error: {value}", CLI_HINT))
        elif member == "Ready":
            self._set_status(BackendStatus("ready", "portal session active"))
            if self._stop_listener.is_set() or generation != self._generation:
                return
        elif self._session_handle and self.status.state == "ready":
            if member == "Activated":
                if value == TOGGLE_ID:
                    self.toggleRequested.emit()
                elif value == PTT_ID:
                    self.pttPressed.emit()
                elif value == LANGUAGE_ID:
                    self.languageRequested.emit()
                elif value == TOGGLE_ALT_ID:
                    self.toggleAltRequested.emit()
                elif value == TRANSLATE_ID:
                    self.translateRequested.emit()
                elif value == COMMAND_ID:
                    self.commandRequested.emit()
            elif member == "Deactivated" and value == PTT_ID:
                self.pttReleased.emit()

    def stop(self) -> None:
        self._generation += 1
        self._stop_listener.set()
        if self._listener_thread is not None:
            if self._listener_thread is not threading.current_thread():
                self._listener_thread.join(timeout=1)
            self._listener_thread = None
        self._session_handle = None


def prefers_portal() -> bool:
    """Portal first on Wayland; X11 grabs are more reliable there."""
    return session_type() == "wayland" or bool(os.environ.get("VISKA_FORCE_PORTAL"))
