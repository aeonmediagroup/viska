"""Dictation language choices shared by the window, tray and global hotkeys."""

from __future__ import annotations

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.models.catalog import load_catalog
from viska.core.models.registry import installed_models, models_dir
from viska.core.settings import ACTIVE_LANGUAGES, SettingsService
from viska.core.state import AppController, AppState

LANGUAGE_NAMES = {
    "sv": "Svenska", "en": "English", "fr": "Français", "de": "Deutsch",
    "es": "Español", "it": "Italiano", "ru": "Русский", "zh": "中文",
    "ja": "日本語", "auto": "Auto",
}


class LanguageController(QObject):
    availableChanged = Signal()
    pendingChanged = Signal(str)

    def __init__(self, settings: SettingsService, state: AppController,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._state = state
        self._pending = ""
        settings.languageFavoritesChanged.connect(self.availableChanged)
        settings.languageModelsChanged.connect(self.availableChanged)
        state.stateChanged.connect(self._on_state_changed)

    def available_codes(self) -> list[str]:
        catalog = load_catalog()
        installed = installed_models(catalog, models_dir(self._settings.models_dir_value()))
        return [code for code in self._settings.language_favorites_value()
                if any(model.supports_language(code) for model in installed)]

    def _available(self) -> list[str]:
        return self.available_codes()

    availableLanguages = Property(
        "QVariantList", _available, notify=availableChanged  # type: ignore[arg-type]
    )

    def _options(self) -> list[dict[str, object]]:
        catalog = load_catalog()
        installed = installed_models(catalog, models_dir(self._settings.models_dir_value()))
        favorites = self._settings.language_favorites_value()
        return [{"code": code, "name": LANGUAGE_NAMES[code],
                 "favorite": code in favorites,
                 "available": any(model.supports_language(code) for model in installed)}
                for code in ACTIVE_LANGUAGES]

    options = Property("QVariantList", _options, notify=availableChanged)  # type: ignore[arg-type]

    def next_code(self) -> str:
        available = self.available_codes()
        if not available:
            return ""
        current = self._pending or self._settings.active_language_value()
        if current not in available:
            return available[0]
        return available[(available.index(current) + 1) % len(available)]

    @Slot()
    def cycle(self) -> None:
        self.select(self.next_code())

    @Slot(str)
    def select(self, code: str) -> None:
        if code not in self.available_codes():
            return
        if self._state.app_state in (AppState.LISTENING, AppState.TRANSCRIBING):
            self._pending = code
            self.pendingChanged.emit(code)
            return
        self._settings._set_language_hint("auto")
        self._settings._set_active_language(code)

    @Slot(str)
    def _on_state_changed(self, state: str) -> None:
        if state != AppState.IDLE.value or not self._pending:
            return
        code, self._pending = self._pending, ""
        self.pendingChanged.emit("")
        if code in self.available_codes():
            self._settings._set_language_hint("auto")
            self._settings._set_active_language(code)

    @Slot()
    def refresh(self) -> None:
        self.availableChanged.emit()
