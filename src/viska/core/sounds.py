"""Optional start/stop/error cues; every unavailable backend degrades to silence."""

from __future__ import annotations

import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject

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
        self._samples: dict[str, tuple[Any, int]] = {}
        self._broken = False
        self._used_sounddevice = False
        self._player = self._find_system_player()

    def play(self, cue: str) -> None:
        if self._broken or cue not in CUES:
            return
        path = SOUNDS_DIR / f"{cue}.wav"
        if self._play_system(path):
            return
        if sys.platform == "win32":
            try:
                import winsound

                winsound.PlaySound(
                    str(path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                )
                return
            except Exception:
                pass
        try:
            import numpy as np
            import sounddevice as sd

            cached = self._samples.get(cue)
            if cached is None:
                with wave.open(str(path), "rb") as audio:
                    if audio.getsampwidth() != 2 or audio.getcomptype() != "NONE":
                        raise ValueError("Unsupported cue WAV format")
                    channels = audio.getnchannels()
                    if channels < 1:
                        raise ValueError("Cue WAV has no channels")
                    samples = np.frombuffer(
                        audio.readframes(audio.getnframes()), dtype="<i2"
                    ).astype(np.float32) * (0.65 / 32768.0)
                    if channels != 1:
                        samples = samples.reshape(-1, channels)
                    cached = (samples, audio.getframerate())
                self._samples[cue] = cached
            # sounddevice.play() creates its own OutputStream; sounddevice.stop()
            # only affects play/rec/playrec, not the recorder's independent InputStream.
            sd.play(*cached)
            self._used_sounddevice = True
        except Exception:
            self._broken = True  # don't retry a dead backend every utterance

    def _find_system_player(self) -> tuple[str, tuple[str, ...]] | None:
        if sys.platform == "darwin":
            players = (("afplay", ("-v", "0.65")),)  # same level as the old QSoundEffect
        elif sys.platform.startswith("linux"):
            players = SYSTEM_PLAYERS
        else:
            return None
        for command, args in players:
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
        """Stop fallback playback, if used, before the application exits."""
        if self._used_sounddevice:
            try:
                import sounddevice as sd

                sd.stop()
            except Exception:
                pass
        self._samples.clear()
        self._broken = True
