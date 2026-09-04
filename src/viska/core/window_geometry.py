"""Small QML bridge for per-screen available desktop geometry."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Slot
from PySide6.QtGui import QGuiApplication, QWindow


class WindowGeometry(QObject):
    @Slot(QObject, result="QVariantMap")
    def availableGeometryFor(self, window: QObject) -> dict[str, int]:
        screen = window.screen() if isinstance(window, QWindow) else None
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return {"x": 0, "y": 0, "width": 0, "height": 0}
        geometry: Any = screen.availableGeometry()
        return {
            "x": geometry.x(),
            "y": geometry.y(),
            "width": geometry.width(),
            "height": geometry.height(),
        }
