"""Native desktop file chooser helpers.

Audio import should use the desktop portal on Linux so KDE/GNOME own the file
picker. Qt Quick's FileDialog can fall back to a Qt-rendered dialog that does
not follow Plasma's dark theme reliably.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
FILE_CHOOSER_IFACE = "org.freedesktop.portal.FileChooser"
REQUEST_IFACE = "org.freedesktop.portal.Request"


class NativeAudioFileChooser(QObject):
    """Open an audio file through the OS-native chooser when available."""

    fileSelected = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus: QDBusConnection | None = None
        self._request_handle = ""
        self._response_slot = b"onResponse(QDBusMessage)"

    def open_portal(self, title: str) -> bool:
        if sys.platform != "linux":
            return False
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return False
        iface = QDBusInterface(PORTAL_SERVICE, PORTAL_PATH, FILE_CHOOSER_IFACE, bus)
        if not iface.isValid() or not iface.property("version"):
            return False

        token = f"viska_audio_{uuid.uuid4().hex}"
        sender = bus.baseService().removeprefix(":").replace(".", "_")
        handle = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        if not bus.connect(
            PORTAL_SERVICE,
            handle,
            REQUEST_IFACE,
            "Response",
            self,
            self._response_slot,
        ):
            return False
        self._bus = bus
        self._request_handle = handle

        reply = iface.call(
            "OpenFile",
            "",
            title,
            {"handle_token": token, "modal": True, "multiple": False},
        )
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            self._disconnect()
            return False
        args = reply.arguments()
        if not args or not hasattr(args[0], "path"):
            self._disconnect()
            return False
        returned_handle = args[0].path()
        if returned_handle and returned_handle != handle:
            self._disconnect()
            if not bus.connect(
                PORTAL_SERVICE,
                returned_handle,
                REQUEST_IFACE,
                "Response",
                self,
                self._response_slot,
            ):
                return False
            self._bus = bus
            self._request_handle = returned_handle
        return True

    def open_qt_native_fallback(self, title: str, folder: str) -> str:
        from PySide6.QtWidgets import QFileDialog

        selected, _filter = QFileDialog.getOpenFileName(
            None,
            title,
            _folder_path(folder),
            "Audio files (*.mp3 *.ogg *.oga *.opus *.wav *.m4a *.aac *.flac *.webm);;"
            "All files (*)",
        )
        return selected

    @Slot(QDBusMessage)
    def onResponse(self, message: QDBusMessage) -> None:
        self._disconnect()
        args = message.arguments()
        response = int(args[0]) if args else 2
        if response != 0 or len(args) < 2:
            return
        results = args[1]
        uris: Any = results.get("uris", []) if isinstance(results, dict) else []
        if uris:
            self.fileSelected.emit(str(uris[0]))

    def _disconnect(self) -> None:
        if self._bus is not None and self._request_handle:
            self._bus.disconnect(
                PORTAL_SERVICE,
                self._request_handle,
                REQUEST_IFACE,
                "Response",
                self,
                self._response_slot,
            )
        self._bus = None
        self._request_handle = ""


def _folder_path(folder: str) -> str:
    cleaned = (folder or "").strip()
    if cleaned.startswith("file:"):
        cleaned = QUrl(cleaned).toLocalFile()
    if not cleaned:
        return str(Path.home())
    path = Path(cleaned).expanduser()
    if path.is_file():
        path = path.parent
    return str(path)
