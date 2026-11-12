"""Best-effort MPRIS pause/resume on a daemon worker; never blocks capture."""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

log = logging.getLogger("viska.mediapause")


def _jeepney() -> Any:
    # jeepney is installed on Linux only; importing it at module level would
    # stop Viska from starting on Windows and macOS.
    import jeepney

    return jeepney


class MprisBus:
    def __init__(self) -> None:
        from jeepney.io.blocking import open_dbus_connection

        self._connection = open_dbus_connection(bus="SESSION", auth_timeout=0.3)

    def players(self, timeout: float) -> list[str]:
        jeepney = _jeepney()
        address = jeepney.DBusAddress("/org/freedesktop/DBus", "org.freedesktop.DBus",
                                      "org.freedesktop.DBus")
        reply = self._connection.send_and_get_reply(jeepney.new_method_call(address, "ListNames"),
                                                     timeout=timeout)
        return list(reply.body[0])

    def playback_status(self, name: str, timeout: float) -> str:
        jeepney = _jeepney()
        address = jeepney.DBusAddress("/org/mpris/MediaPlayer2", name,
                                      "org.freedesktop.DBus.Properties")
        message = jeepney.new_method_call(address, "Get", "ss", (
            "org.mpris.MediaPlayer2.Player", "PlaybackStatus"))
        reply = self._connection.send_and_get_reply(message, timeout=timeout)
        return str(reply.body[0][1])

    def control(self, name: str, action: str, timeout: float) -> None:
        jeepney = _jeepney()
        address = jeepney.DBusAddress("/org/mpris/MediaPlayer2", name,
                                      "org.mpris.MediaPlayer2.Player")
        self._connection.send_and_get_reply(jeepney.new_method_call(address, action),
                                            timeout=timeout)


class MediaPause:
    """Serialize pause/resume on a worker and resume only players still paused."""

    def __init__(self, bus: Any = None) -> None:
        self._bus = bus
        self._paused: list[str] = []
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._resume_requested = False
        self._generation = 0

    def _client(self) -> Any:
        if self._bus is not None:
            return self._bus
        return MprisBus()

    def _run(self, pause: bool, generation: int = 0) -> None:
        try:
            bus = self._client()
            if pause:
                paused = []
                for name in bus.players(timeout=0.3):
                    with self._lock:
                        if generation != self._generation:
                            return
                    if (name.startswith("org.mpris.MediaPlayer2.")
                            and not name.endswith("playerctld")):
                        try:
                            if bus.playback_status(name, timeout=0.3) == "Playing":
                                bus.control(name, "Pause", timeout=0.3)
                                paused.append(name)
                        except Exception:
                            log.debug("Could not pause MPRIS player", exc_info=True)
                with self._lock:
                    if generation != self._generation:
                        return
                    self._paused = paused
                    resume = self._resume_requested
                    self._resume_requested = False
                if resume:
                    self._run(False, generation)
            else:
                with self._lock:
                    paused, self._paused = self._paused, []
                for name in paused:
                    with self._lock:
                        if generation != self._generation:
                            return
                    try:
                        if bus.playback_status(name, timeout=0.3) == "Paused":
                            bus.control(name, "Play", timeout=0.3)
                    except Exception:
                        log.debug("Could not resume MPRIS player", exc_info=True)
        except Exception:
            log.debug("MPRIS session unavailable", exc_info=True)

    def pause(self) -> None:
        if sys.platform == "linux":
            with self._lock:
                self._generation += 1
                generation = self._generation
                self._resume_requested = False
            self._worker = threading.Thread(target=self._run, args=(True, generation),
                                            daemon=True)
            self._worker.start()

    def resume(self) -> None:
        if sys.platform == "linux":
            with self._lock:
                if self._worker is not None and self._worker.is_alive():
                    self._resume_requested = True
                    return
                generation = self._generation
            threading.Thread(target=self._run, args=(False, generation), daemon=True).start()
