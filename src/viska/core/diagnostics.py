"""Privacy-safe runtime diagnostics exposed to QML."""

from __future__ import annotations

import platform
import re
from collections.abc import Callable

from PySide6.QtCore import Property, QObject, Slot
from PySide6.QtGui import QGuiApplication

from viska import __version__

EngineStatusProvider = Callable[[], tuple[str, str]]

_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
_SAFE_STATUSES = {"available", "configured", "loading", "ready", "unavailable"}


def _safe_token(value: str, fallback: str) -> str:
    return value if _SAFE_TOKEN.fullmatch(value) else fallback


class DiagnosticsController(QObject):
    """Build and copy a small allowlisted report without exception details."""

    def __init__(
        self,
        engine_status_provider: EngineStatusProvider,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._engine_status_provider = engine_status_provider

    def _get_report_text(self) -> str:
        try:
            engine, status = self._engine_status_provider()
        except Exception:
            engine, status = "unknown", "unavailable"
        engine = _safe_token(engine, "unknown")
        status = status if status in _SAFE_STATUSES else "unavailable"
        system = _safe_token(platform.system(), "unknown")
        release = _safe_token(platform.release(), "unknown")
        architecture = _safe_token(platform.machine(), "unknown")
        return "\n".join(
            (
                "Viska diagnostics",
                f"version: {__version__}",
                f"os: {system} {release}",
                f"architecture: {architecture}",
                f"engine: {engine}",
                f"engine_status: {status}",
            )
        )

    reportText = Property(str, _get_report_text)

    @Slot(result=bool)
    def copyDiagnostics(self) -> bool:
        try:
            clipboard = QGuiApplication.clipboard()
            if clipboard is None:
                return False
            clipboard.setText(self._get_report_text())
            return True
        except Exception:
            return False
