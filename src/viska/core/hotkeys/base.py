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

from PySide6.QtCore import QObject, Signal

from viska.core.status import UNPROBED, BackendStatus

__all__ = ["BackendStatus", "Capability", "HotkeyBackend", "UNPROBED", "session_type"]


class Capability(enum.Flag):
    TOGGLE = enum.auto()
    PUSH_TO_TALK = enum.auto()
    DOUBLE_TAP = enum.auto()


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
    toggleAltRequested = Signal()  # record with the opposite of the auto-proofread switch
    commandRequested = Signal()
    translateRequested = Signal()  # record, then translate the text
    languageRequested = Signal()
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

    def mark_failed(self, detail: str, fix_hint: str = "") -> None:
        """Used by the manager when a backend raised despite the contract."""
        self._set_status(BackendStatus("unavailable", detail, fix_hint))

    def probe(self) -> BackendStatus:
        """Cheap availability check; must never raise."""
        raise NotImplementedError

    def start(self) -> bool:
        """Begin listening; returns False (with status set) on failure."""
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError
