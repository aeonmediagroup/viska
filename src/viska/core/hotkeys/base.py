"""HotkeyBackend base: capabilities, probe/status contract, signals.

Backends must degrade gracefully: a failed probe yields an `unavailable`
status with a fix hint that the settings UI renders live — never a
crash. (QObject classes avoid ABCMeta on purpose: Qt's metaclass does
not combine with abc's.)
"""

from __future__ import annotations

import enum
import os
from collections.abc import Mapping
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal


class Capability(enum.Flag):
    TOGGLE = enum.auto()
    PUSH_TO_TALK = enum.auto()
    DOUBLE_TAP = enum.auto()


@dataclass(frozen=True)
class BackendStatus:
    """ready | degraded | unavailable(reason, fix_hint) — D? error philosophy."""

    state: str  # "ready" | "degraded" | "unavailable"
    detail: str = ""
    fix_hint: str = ""

    @property
    def usable(self) -> bool:
        return self.state in ("ready", "degraded")


UNPROBED = BackendStatus("unavailable", "not probed yet")


def session_type(env: Mapping[str, str] | None = None) -> str:
    """"wayland", "x11" or "" (unknown/none)."""
    env = os.environ if env is None else env
    return env.get("XDG_SESSION_TYPE", "").lower()


class HotkeyBackend(QObject):
    """Subclasses override probe()/start()/stop()."""

    id: str = "base"
    name: str = "Base"
    capabilities: Capability = Capability.TOGGLE

    toggleRequested = Signal()
    pttPressed = Signal()
    pttReleased = Signal()
    statusChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status = UNPROBED

    @property
    def status(self) -> BackendStatus:
        return self._status

    def _set_status(self, status: BackendStatus) -> None:
        if status != self._status:
            self._status = status
            self.statusChanged.emit()

    def probe(self) -> BackendStatus:
        """Cheap availability check; must never raise."""
        raise NotImplementedError

    def start(self) -> bool:
        """Begin listening; returns False (with status set) on failure."""
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError
