"""Settings: schema'd dataclass persisted as JSON in the XDG config dir.

The JSON file holds non-secret configuration only (API keys go to the
system keyring, see docs/ARCHITECTURE.md D6). A corrupt file is moved
aside and replaced with defaults — settings trouble must never prevent
the app from starting.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import platformdirs
from PySide6.QtCore import Property, QObject, Signal

THEMES = ("system", "light", "dark")

# "system" or an ISO 639-1 code with a bundled translation (en is the source).
UI_LANGUAGES = ("system", "en", "sv")


@dataclass
class Settings:
    """Everything Viska persists between runs. One field per setting."""

    schema_version: int = 1
    language: str = "system"  # UI language: one of UI_LANGUAGES
    theme: str = "system"  # one of THEMES
    audio_device: str = "default"  # input device name, "default" = system default
    vad_enabled: bool = True  # Silero when available, amplitude fallback otherwise
    silence_autostop_seconds: float = 2.0  # 0 disables silence auto-stop
    model_id: str = ""  # selected catalog model; "" = best installed/recommended
    models_dir: str = ""  # storage override; "" = XDG data dir
    language_hint: str = "auto"  # transcription language, "auto" = detect
    stt_threads: int = 0  # whisper.cpp threads; 0 = cpu_count - 1


def _accepted(default: object, value: object) -> object | None:
    """Exact-type check (bool is not int here); ints promote to float fields."""
    if isinstance(default, bool):
        return value if type(value) is bool else None
    if isinstance(default, int):
        return value if type(value) is int else None
    if isinstance(default, float):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None
    return value if type(value) is type(default) else None


def _coerced(raw: dict[str, object]) -> Settings:
    """Build Settings from untrusted JSON: bad types/values fall back per field."""
    defaults = Settings()
    settings = Settings()
    for field in fields(Settings):
        value = _accepted(getattr(defaults, field.name), raw.get(field.name))
        if value is not None:
            setattr(settings, field.name, value)
    if settings.theme not in THEMES:
        settings.theme = defaults.theme
    if settings.language not in UI_LANGUAGES:
        settings.language = defaults.language
    settings.schema_version = defaults.schema_version
    return settings


def default_config_path() -> Path:
    # ~/.config/viska/config.json on Linux (XDG), the platform dir elsewhere.
    return Path(platformdirs.user_config_dir("viska")) / "config.json"


class SettingsService(QObject):
    """Loads, validates and persists Settings; emits per-field change signals."""

    languageChanged = Signal(str)
    themeChanged = Signal(str)
    audioDeviceChanged = Signal(str)

    def __init__(self, path: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = path or default_config_path()
        self._settings = self._load()

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> Settings:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            self._back_up_corrupt_file()
            return Settings()
        if not isinstance(raw, dict):
            self._back_up_corrupt_file()
            return Settings()
        return _coerced(raw)

    def _back_up_corrupt_file(self) -> None:
        backup = self._path.with_suffix(".json.bak")
        with contextlib.suppress(OSError):
            os.replace(self._path, backup)

    def save(self) -> None:
        """Atomic write: never leave a half-written config behind."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        body = json.dumps(asdict(self._settings), indent=2, sort_keys=True) + "\n"
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self._path)

    def _get_language(self) -> str:
        return self._settings.language

    def _set_language(self, value: str) -> None:
        if value not in UI_LANGUAGES or value == self._settings.language:
            return
        self._settings.language = value
        self.save()
        self.languageChanged.emit(value)

    def _get_theme(self) -> str:
        return self._settings.theme

    def _set_theme(self, value: str) -> None:
        if value not in THEMES or value == self._settings.theme:
            return
        self._settings.theme = value
        self.save()
        self.themeChanged.emit(value)

    def _get_audio_device(self) -> str:
        return self._settings.audio_device

    def _set_audio_device(self, value: str) -> None:
        if not value or value == self._settings.audio_device:
            return
        self._settings.audio_device = value
        self.save()
        self.audioDeviceChanged.emit(value)

    language = Property(str, _get_language, _set_language, notify=languageChanged)
    theme = Property(str, _get_theme, _set_theme, notify=themeChanged)
    audioDevice = Property(str, _get_audio_device, _set_audio_device, notify=audioDeviceChanged)
