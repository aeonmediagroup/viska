"""Audio cues (start/stop/error) via QtMultimedia, fully optional.

Missing multimedia backends (headless CI, stripped installs) must never
break dictation — every failure path degrades to silence.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl

SOUNDS_DIR = Path(__file__).parent.parent / "data" / "sounds"

CUES = ("start", "stop", "error")


class CuePlayer(QObject):
    """Create in the GUI thread; play() is a no-op when audio is unavailable."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._effects: dict[str, Any] = {}
        self._broken = False

    def play(self, cue: str) -> None:
        if self._broken or cue not in CUES:
            return
        try:
            effect = self._effects.get(cue)
            if effect is None:
                from PySide6.QtMultimedia import QSoundEffect

                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(str(SOUNDS_DIR / f"{cue}.wav")))
                effect.setVolume(0.6)
                self._effects[cue] = effect
            effect.play()
        except Exception:
            self._broken = True  # don't retry a dead backend every utterance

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
