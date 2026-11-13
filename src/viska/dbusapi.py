"""D-Bus service se.idealvision.viska (QtDBus).

Registration degrades gracefully: no session bus (macOS dev box, broken
session) means the service is simply unavailable and the CLI falls back
to the local socket channel — never a crash.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import ClassInfo, Property, QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection

from viska import APP_ID
from viska.core.state import AppController

OBJECT_PATH = "/se/idealvision/viska"


@dataclass(frozen=True)
class DBusStatus:
    """ready | unavailable(reason) — shown in settings once that UI exists (M2)."""

    available: bool
    detail: str


# type ignores: PySide6 stubs miss ClassInfo's dict form and decorator __call__
@ClassInfo({"D-Bus Interface": APP_ID})  # type: ignore[call-arg]
class ViskaDBusService(QObject):  # type: ignore[operator]
    """Exported methods/signals follow the sketch in docs/ARCHITECTURE.md."""

    StateChanged = Signal(str)

    def __init__(
        self,
        controller: AppController,
        actions: object | None = None,
        show_settings: Callable[[], None] | None = None,
        status_provider: Callable[[], str] | None = None,
        parent: QObject | None = None,
        app_probe: Any = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._app_probe = app_probe
        # The action target (DictationService in the app; the bare controller
        # in tests) provides toggle/startListening/stopListening.
        self._actions: Any = actions if actions is not None else controller
        self._show_settings = show_settings
        self._status_provider = status_provider
        controller.stateChanged.connect(self.StateChanged)

    @Slot(str, str)
    def ReportActiveApp(self, nonce: str, app_id: str) -> None:
        if self._app_probe is not None:
            self._app_probe.report_active_app(nonce, app_id)

    @Slot(str)
    def StartListening(self, mode: str = "toggle") -> None:
        # mode (toggle | ptt) becomes meaningful with hotkeys in M2.
        self._actions.startListening()

    @Slot()
    def StopListening(self) -> None:
        self._actions.stopListening()

    @Slot()
    def Toggle(self) -> None:
        self._actions.toggle()

    @Slot()
    def Translate(self) -> None:
        self._actions.toggleTranslate()

    @Slot()
    def Command(self) -> None:
        self._actions.toggleCommand()

    @Slot()
    def Cancel(self) -> None:
        self._actions.cancel()

    @Slot(result=str)
    def Status(self) -> str:
        return self._status_provider() if self._status_provider is not None else "{}"

    @Slot()
    def ShowSettings(self) -> None:
        # Until a settings view exists (M1+), this raises the main window.
        if self._show_settings is not None:
            self._show_settings()

    def _get_state(self) -> str:
        return self._controller.app_state.value

    State = Property(str, _get_state)


def register_dbus(
    service: ViskaDBusService, connection: QDBusConnection | None = None
) -> DBusStatus:
    """Claim the well-known name and export the service object."""
    bus = QDBusConnection.sessionBus() if connection is None else connection
    if not bus.isConnected():
        return DBusStatus(False, "session bus unavailable")
    if not bus.registerService(APP_ID):
        return DBusStatus(False, f"could not claim {APP_ID} (name already taken?)")
    flags = (
        QDBusConnection.RegisterOption.ExportAllSlots
        | QDBusConnection.RegisterOption.ExportAllSignals
        | QDBusConnection.RegisterOption.ExportAllProperties
    )
    if not bus.registerObject(OBJECT_PATH, service, flags):
        bus.unregisterService(APP_ID)
        return DBusStatus(False, f"could not export object at {OBJECT_PATH}")
    return DBusStatus(True, f"{APP_ID} registered on the session bus")
