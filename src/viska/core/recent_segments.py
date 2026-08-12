"""Session-only clipboard for the most recent completed dictation segments.

Unlike :mod:`viska.core.history`, recent segments are never written to disk.
They are a small, convenient working clipboard that vanishes when Viska exits.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.inject.backends import set_clipboard
from viska.core.settings import SettingsService


class RecentSegmentsController(QObject):
    """Expose a bounded, in-memory newest-first segment list to QML."""

    rowsChanged = Signal()

    def __init__(self, settings: SettingsService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._rows: list[dict[str, Any]] = []
        settings.recentSegmentsEnabledChanged.connect(self._on_enabled_changed)
        settings.recentSegmentsLimitChanged.connect(self._on_limit_changed)

    def record(self, text: str, source: str) -> None:
        """Remember one effective final transcript, without de-duplicating it."""
        if not text or not self._settings.recent_segments_enabled_value():
            return
        self._rows.insert(
            0,
            {
                "ts": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
                "source": source,
                "text": text,
            },
        )
        self._trim()
        self.rowsChanged.emit()

    @Slot()
    def clear(self) -> None:
        if not self._rows:
            return
        self._rows.clear()
        self.rowsChanged.emit()

    @Slot(str, result=bool)
    def copy(self, text: str) -> bool:
        return bool(text) and set_clipboard(text)

    def _on_enabled_changed(self, enabled: bool) -> None:
        if not enabled:
            self.clear()

    def _on_limit_changed(self, _limit: int) -> None:
        before = len(self._rows)
        self._trim()
        if len(self._rows) != before:
            self.rowsChanged.emit()

    def _trim(self) -> None:
        limit = self._settings.recent_segments_limit_value()
        del self._rows[limit:]

    def _get_rows(self) -> list[dict[str, Any]]:
        return self._rows

    rows = Property("QVariantList", _get_rows, notify=rowsChanged)  # type: ignore[arg-type]
