"""Mic-test controller for QML: device picker + live level meter.

Imports the audio stack lazily so the app shell works without the [stt]
extra — the dialog then shows why the microphone is unavailable.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot


class MicTester(QObject):
    levelChanged = Signal(float)
    activeChanged = Signal(bool)
    devicesChanged = Signal()
    statusChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._recorder: Any = None
        self._level = 0.0
        self._active = False
        self._devices: list[dict[str, object]] = []
        self._available = False
        self._status = ""

    def _set_status(self, available: bool, detail: str) -> None:
        self._available = available
        self._status = detail
        self.statusChanged.emit()

    def _set_active(self, active: bool) -> None:
        if active == self._active:
            return
        self._active = active
        self.activeChanged.emit(active)

    def _set_level(self, level: float) -> None:
        self._level = level
        self.levelChanged.emit(level)

    def _on_error(self, message: str) -> None:
        self._set_status(False, message)
        self._set_active(False)
        self._set_level(0.0)

    @Slot()
    def refresh(self) -> None:
        try:
            from viska.core.audio import list_input_devices, probe_audio
        except Exception as exc:  # [stt] extra not installed
            self._devices = []
            self._set_status(False, str(exc))
            self.devicesChanged.emit()
            return
        status = probe_audio()
        self._devices = [
            {"name": d.name, "isDefault": d.is_default} for d in list_input_devices()
        ]
        self.devicesChanged.emit()
        self._set_status(status.available, status.detail)

    @Slot(str)
    def start(self, device_name: str = "default") -> None:
        if self._active:
            return
        try:
            if self._recorder is None:
                from viska.core.audio import AudioRecorder

                self._recorder = AudioRecorder(self)
                self._recorder.levelChanged.connect(self._set_level)
                self._recorder.errorOccurred.connect(self._on_error)
        except Exception as exc:
            self._set_status(False, str(exc))
            return
        if self._recorder.start(device_name):
            self._set_active(True)

    @Slot()
    def stop(self) -> None:
        if self._recorder is not None:
            self._recorder.stop()
        self._set_active(False)
        self._set_level(0.0)

    def _get_level(self) -> float:
        return self._level

    def _get_active(self) -> bool:
        return self._active

    def _get_available(self) -> bool:
        return self._available

    def _get_status(self) -> str:
        return self._status

    def _get_devices(self) -> list[dict[str, object]]:
        return self._devices

    level = Property(float, _get_level, notify=levelChanged)
    active = Property(bool, _get_active, notify=activeChanged)
    available = Property(bool, _get_available, notify=statusChanged)
    status = Property(str, _get_status, notify=statusChanged)
    devices = Property("QVariantList", _get_devices, notify=devicesChanged)  # type: ignore[arg-type]
