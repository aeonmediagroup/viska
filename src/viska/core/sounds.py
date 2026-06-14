"""Audio cues (start/stop/error), fully optional.

Missing audio players or multimedia backends (headless CI, stripped
installs) must never break dictation — every failure path degrades to
silence.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl

SOUNDS_DIR = Path(__file__).parent.parent / "data" / "sounds"

CUES = ("start", "stop", "error")

SYSTEM_PLAYERS = (
    ("pw-play", ()),
    ("paplay", ()),
    ("aplay", ("-q",)),
    ("canberra-gtk-play", ("-f",)),
)


class CuePlayer(QObject):
    """Create in the GUI thread; play() is a no-op when audio is unavailable."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._effects: dict[str, Any] = {}
        self._broken = False
        self._player = self._find_system_player()

    def play(self, cue: str) -> None:
        if self._broken or cue not in CUES:
            return
        path = SOUNDS_DIR / f"{cue}.wav"
        if self._play_system(path):
            return
        try:
            effect = self._effects.get(cue)
            if effect is None:
                from PySide6.QtMultimedia import QSoundEffect

                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(str(path)))
                effect.setVolume(0.65)
                self._effects[cue] = effect
            effect.play()
        except Exception:
            self._broken = True  # don't retry a dead backend every utterance

    def _find_system_player(self) -> tuple[str, tuple[str, ...]] | None:
        for command, args in SYSTEM_PLAYERS:
            path = shutil.which(command)
            if path is not None:
                return path, args
        return None

    def _play_system(self, path: Path) -> bool:
        if self._player is None:
            return False
        command, args = self._player
        try:
            subprocess.Popen(
                [command, *args, str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except Exception:
            self._player = None
            return False

    def shutdown(self) -> None:
        """Destroy the effects while the app is still healthy.

        QtMultimedia's PipeWire engine segfaults when QSoundEffect objects
        are torn down inside the QApplication destructor at interpreter
        exit (Kubuntu coredump: pw_stream_disconnect in ~QRtAudioEngine).
        Dropping them here, on aboutToQuit, avoids that path.
        """
        for effect in self._effects.values():
            try:
                effect.stop()
                effect.setParent(None)
            except Exception:
                pass
        self._effects.clear()
        self._broken = True  # no new effects after shutdown
