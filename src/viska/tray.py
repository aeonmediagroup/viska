"""System tray icon with a state menu.

The tray is optional plumbing: when no tray is available (some Wayland
setups, headless tests) the app keeps running with the window only.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, QRect, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from viska.core.state import AppController, AppState

_STATE_COLORS = {
    AppState.IDLE: "#607d8b",
    AppState.LISTENING: "#d32f2f",
    AppState.TRANSCRIBING: "#f9a825",
    AppState.ERROR: "#b00020",
}


def make_tray_icon(state: AppState) -> QIcon:
    """Paint a simple state-colored badge until real artwork lands (M5)."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(_STATE_COLORS[state]))
    painter.drawEllipse(4, 4, size - 8, size - 8)
    painter.setPen(QColor("white"))
    font = QFont()
    font.setBold(True)
    font.setPixelSize(36)
    painter.setFont(font)
    painter.drawText(QRect(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "V")
    painter.end()
    return QIcon(pixmap)


class TrayIcon(QSystemTrayIcon):
    """Tray icon whose icon, tooltip and menu follow the dictation state."""

    showWindowRequested = Signal()
    quitRequested = Signal()

    def __init__(
        self,
        controller: AppController,
        actions: Any = None,  # toggle() provider: DictationService in the app
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._actions = actions if actions is not None else controller

        menu = QMenu()
        self._state_action = QAction(menu)
        self._state_action.setEnabled(False)
        menu.addAction(self._state_action)
        menu.addSeparator()
        self._toggle_action = QAction(menu)
        self._toggle_action.triggered.connect(self._actions.toggle)
        menu.addAction(self._toggle_action)
        self._show_action = QAction(menu)
        self._show_action.triggered.connect(self.showWindowRequested)
        menu.addAction(self._show_action)
        menu.addSeparator()
        self._quit_action = QAction(menu)
        self._quit_action.triggered.connect(self.quitRequested)
        menu.addAction(self._quit_action)
        self.setContextMenu(menu)
        self._menu = menu  # keep alive; QSystemTrayIcon does not take ownership

        controller.stateChanged.connect(self._sync)
        self.activated.connect(self._on_activated)
        self.retranslate()

    def retranslate(self) -> None:
        """Re-fetch every visible string; called after a language switch."""
        self._show_action.setText(self.tr("Show window"))
        self._quit_action.setText(self.tr("Quit"))
        self._sync()

    def _state_label(self, state: AppState) -> str:
        labels = {
            AppState.IDLE: self.tr("Idle"),
            AppState.LISTENING: self.tr("Listening"),
            AppState.TRANSCRIBING: self.tr("Transcribing"),
            AppState.ERROR: self.tr("Error"),
        }
        return labels[state]

    def _sync(self) -> None:
        state = self._controller.app_state
        self.setIcon(make_tray_icon(state))
        label = self._state_label(state)
        self.setToolTip(self.tr("Viska — %1").replace("%1", label))
        self._state_action.setText(label)
        if state is AppState.LISTENING:
            self._toggle_action.setText(self.tr("Stop dictation"))
        else:
            self._toggle_action.setText(self.tr("Start dictation"))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.showWindowRequested.emit()
