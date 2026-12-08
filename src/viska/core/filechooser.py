"""Native desktop file chooser helpers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QObject, QUrl

VIDEO_EXTENSIONS = (
    "mp4", "m4v", "mov", "mkv", "avi", "wmv", "mpg", "mpeg", "mts", "m2ts", "3gp",
)
AUDIO_EXTENSIONS = (
    "mp3", "ogg", "oga", "opus", "wav", "m4a", "aac", "flac", "webm", *VIDEO_EXTENSIONS,
)
AUDIO_GLOB = " ".join(f"*.{ext}" for ext in AUDIO_EXTENSIONS)
AUDIO_FILTER = f"Audio and video files ({AUDIO_GLOB})"


class NativeAudioFileChooser(QObject):
    """Open audio files through the desktop's own picker when possible."""

    def open(self, title: str, folder: str) -> str:
        start_dir = _folder_path(folder)
        for opener in (self._open_kdialog, self._open_zenity):
            selected = opener(title, start_dir)
            if selected is not None:
                return selected
        return self._open_qt_native_fallback(title, start_dir)

    def _open_kdialog(self, title: str, folder: str) -> str | None:
        if shutil.which("kdialog") is None:
            return None
        result = subprocess.run(
            ["kdialog", "--title", title, "--getopenfilename", folder, AUDIO_FILTER],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        if result.stderr.strip():
            return None
        return ""

    def _open_zenity(self, title: str, folder: str) -> str | None:
        if shutil.which("zenity") is None:
            return None
        result = subprocess.run(
            [
                "zenity",
                "--file-selection",
                f"--title={title}",
                f"--filename={_folder_for_zenity(folder)}",
                f"--file-filter={AUDIO_FILTER} | {AUDIO_GLOB}",
                "--file-filter=All files | *",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        if result.stderr.strip():
            return None
        return ""

    def _open_qt_native_fallback(self, title: str, folder: str) -> str:
        from PySide6.QtWidgets import QFileDialog

        selected, _filter = QFileDialog.getOpenFileName(
            None,
            title,
            folder,
            f"{AUDIO_FILTER};;All files (*)",
        )
        return selected


class NativeSaveFileChooser(QObject):
    """Ask where to save a file through the desktop's own picker when possible.

    Returns the chosen path, or "" when the user cancelled.
    """

    def save(self, title: str, suggested: str, name_filter: str) -> str:
        """``name_filter`` is "Label (*.ext)"; ``suggested`` is a full path."""
        for saver in (self._save_kdialog, self._save_zenity):
            selected = saver(title, suggested, name_filter)
            if selected is not None:
                return selected
        from PySide6.QtWidgets import QFileDialog

        selected, _filter = QFileDialog.getSaveFileName(None, title, suggested, name_filter)
        return selected

    def _save_kdialog(self, title: str, suggested: str, name_filter: str) -> str | None:
        if shutil.which("kdialog") is None:
            return None
        result = subprocess.run(
            ["kdialog", "--title", title, "--getsavefilename", suggested, name_filter],
            check=False, capture_output=True, text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        return None if result.stderr.strip() else ""

    def _save_zenity(self, title: str, suggested: str, name_filter: str) -> str | None:
        if shutil.which("zenity") is None:
            return None
        label, _, pattern = name_filter.partition("(")
        result = subprocess.run(
            ["zenity", "--file-selection", "--save", "--confirm-overwrite", f"--title={title}",
             f"--filename={suggested}", f"--file-filter={label.strip()} | {pattern.rstrip(')')}"],
            check=False, capture_output=True, text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        return None if result.stderr.strip() else ""


def _folder_path(folder: str) -> str:
    cleaned = (folder or "").strip()
    if cleaned.startswith("file:"):
        cleaned = QUrl(cleaned).toLocalFile()
    if not cleaned:
        return str(Path.home())
    path = Path(cleaned).expanduser()
    if path.is_file():
        path = path.parent
    return str(path)


def _folder_for_zenity(folder: str) -> str:
    return str(Path(folder).expanduser()) + "/"
