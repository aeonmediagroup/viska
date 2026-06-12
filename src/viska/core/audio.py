"""Audio capture: device enumeration, 16 kHz mono pipeline, level meter.

sounddevice/PortAudio is an optional dependency (the [stt] extra). Every
entry point degrades gracefully when it is missing or when no microphone
exists — capture trouble is surfaced as signals/status, never a crash.

Audio stays in memory only (privacy rule: nothing is persisted unless
the user enables history, which does not exist yet).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

TARGET_RATE = 16_000  # what Whisper wants


@dataclass(frozen=True)
class AudioDevice:
    id: int
    name: str
    default_samplerate: int
    is_default: bool


@dataclass(frozen=True)
class AudioStatus:
    """ready | unavailable(reason) — rendered in the mic dialog."""

    available: bool
    detail: str


def _sounddevice():  # noqa: ANN202 — typed as Any on purpose (optional import)
    import sounddevice

    return sounddevice


def probe_audio() -> AudioStatus:
    try:
        sd = _sounddevice()
    except Exception as exc:  # ImportError or PortAudio load failure
        return AudioStatus(False, f"sounddevice unavailable: {exc}")
    try:
        if not list_input_devices():
            return AudioStatus(False, "no input devices found")
    except Exception as exc:
        return AudioStatus(False, f"device query failed: {exc}")
    return AudioStatus(True, f"PortAudio {sd.get_portaudio_version()[1]}")


def list_input_devices() -> list[AudioDevice]:
    try:
        sd = _sounddevice()
        devices = sd.query_devices()
        default_index = sd.default.device[0]
    except Exception:
        return []
    result = []
    for dev in devices:
        if dev["max_input_channels"] <= 0:
            continue
        result.append(
            AudioDevice(
                id=dev["index"],
                name=dev["name"],
                default_samplerate=int(dev["default_samplerate"]),
                is_default=dev["index"] == default_index,
            )
        )
    return result


def find_device(name: str) -> int | None:
    """Settings store the device by name ("default" = system default)."""
    devices = list_input_devices()
    if not devices:
        return None
    if name != "default":
        for dev in devices:
            if dev.name == name:
                return dev.id
    for dev in devices:
        if dev.is_default:
            return dev.id
    return devices[0].id


def to_mono(block: np.ndarray) -> np.ndarray:
    if block.ndim == 1:
        return block.astype(np.float32, copy=False)
    return block.astype(np.float32, copy=False).mean(axis=1)


def resample(block: np.ndarray, src_rate: int, dst_rate: int = TARGET_RATE) -> np.ndarray:
    """Linear-interpolation resample — plenty for 16 kHz speech."""
    if src_rate == dst_rate or block.size == 0:
        return block.astype(np.float32, copy=False)
    n_out = max(1, round(block.size * dst_rate / src_rate))
    x_out = np.linspace(0.0, block.size - 1, n_out)
    x_in = np.arange(block.size, dtype=np.float64)
    return np.interp(x_out, x_in, block).astype(np.float32)


def rms_level(block: np.ndarray) -> float:
    """0..1 level for the meter; speech peaks well below full scale."""
    if block.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(block, dtype=np.float64))))
    return min(1.0, rms * 4.0)  # gain so normal speech reaches mid-meter


class AudioRecorder(QObject):
    """Capture device blocks → 16 kHz mono float32 utterance buffer.

    `feed()` is the testable core; the PortAudio callback just forwards
    into it. Signals may be emitted from the audio thread — Qt delivers
    them queued to the GUI thread.
    """

    levelChanged = Signal(float)
    frameCaptured = Signal(object)  # np.ndarray float32 @ 16 kHz
    started = Signal()
    stopped = Signal(object)  # full utterance, np.ndarray float32 @ 16 kHz
    errorOccurred = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stream: Any = None
        self._buffer: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._recording = False

    @property
    def is_recording(self) -> bool:
        return self._recording

    @Slot(str)
    def start(self, device_name: str = "default") -> bool:
        if self._recording:
            return True
        device = find_device(device_name)
        if device is None:
            self.errorOccurred.emit(self.tr("No microphone found"))
            return False
        try:
            sd = _sounddevice()
            src_rate = int(sd.query_devices(device)["default_samplerate"])

            def callback(indata: np.ndarray, frames: int, time, status) -> None:  # noqa: ANN001
                self.feed(indata.copy(), src_rate)

            self._stream = sd.InputStream(
                device=device,
                channels=1,
                samplerate=src_rate,
                dtype="float32",
                callback=callback,
            )
            self._stream.start()
        except Exception as exc:
            self._stream = None
            self.errorOccurred.emit(str(exc))
            return False
        with self._lock:
            self._buffer = []
        self._recording = True
        self.started.emit()
        return True

    def feed(self, block: np.ndarray, src_rate: int) -> None:
        """Process one device block (also the unit-test entry point)."""
        frame = resample(to_mono(block), src_rate)
        with self._lock:
            self._buffer.append(frame)
        self.levelChanged.emit(rms_level(frame))
        self.frameCaptured.emit(frame)

    @Slot()
    def stop(self) -> np.ndarray:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass  # the device may have vanished mid-recording
            self._stream = None
        with self._lock:
            utterance = (
                np.concatenate(self._buffer)
                if self._buffer
                else np.zeros(0, dtype=np.float32)
            )
            self._buffer = []
        was_recording = self._recording
        self._recording = False
        if was_recording:
            self.levelChanged.emit(0.0)
            self.stopped.emit(utterance)
        return utterance
