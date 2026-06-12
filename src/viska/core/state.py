"""Application dictation state.

M0 ships the state plumbing only; audio capture and engines land in M1,
so toggling merely flips idle <-> listening for now.
"""

from __future__ import annotations

import enum

from PySide6.QtCore import Property, QObject, Signal, Slot


class AppState(enum.StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    ERROR = "error"


class AppController(QObject):
    """Owns the dictation state; tray, QML and D-Bus all observe it."""

    stateChanged = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = AppState.IDLE

    @property
    def app_state(self) -> AppState:
        return self._state

    def _set_state(self, state: AppState) -> None:
        if state is self._state:
            return
        self._state = state
        self.stateChanged.emit(state.value)

    def _get_state(self) -> str:
        return self._state.value

    def _get_listening(self) -> bool:
        return self._state is AppState.LISTENING

    state = Property(str, _get_state, notify=stateChanged)
    listening = Property(bool, _get_listening, notify=stateChanged)

    @Slot()
    def toggle(self) -> None:
        if self._state is AppState.LISTENING:
            self.stopListening()
        else:
            self.startListening()

    @Slot()
    def startListening(self) -> None:
        self._set_state(AppState.LISTENING)

    @Slot()
    def stopListening(self) -> None:
        self._set_state(AppState.IDLE)

    @Slot()
    def startTranscribing(self) -> None:
        self._set_state(AppState.TRANSCRIBING)

    @Slot()
    def reset(self) -> None:
        self._set_state(AppState.IDLE)

    @Slot()
    def fail(self) -> None:
        self._set_state(AppState.ERROR)
