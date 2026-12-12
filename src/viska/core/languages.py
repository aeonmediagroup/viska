"""Dictation language choices shared by the window, tray and global hotkeys."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.engines.remote import REMOTE_HOST_ENGINE_ID
from viska.core.models.catalog import load_catalog
from viska.core.models.registry import installed_models, is_installed, models_dir, select_model
from viska.core.settings import ACTIVE_LANGUAGES, SettingsService
from viska.core.state import AppController, AppState

if TYPE_CHECKING:
    from viska.core.models.catalog import CatalogModel
    from viska.core.remotehost import RemoteHostController


def _safe_catalog_problem(problem: str) -> str:
    """Do not include raw rejected catalog entries (which may contain credentials)."""
    if ": " not in problem:
        return "invalid catalog entry [details redacted]"
    source, detail = problem.split(": ", 1)
    if detail.startswith(("entry is not an object:", "entry without a valid id:")):
        return f"{source}: invalid entry [details redacted]"
    if detail.startswith("unreadable ("):
        return f"{source}: unreadable (details redacted)"
    if ": " in detail:
        _model_id, reason = detail.split(": ", 1)
        if reason.startswith("missing required field "):
            return f"{source}: missing required field [details redacted]"
    return problem


LANGUAGE_NAMES = {
    "sv": "Svenska", "en": "English", "fr": "Français", "de": "Deutsch",
    "es": "Español", "it": "Italiano", "ru": "Русский", "zh": "中文",
    "ja": "日本語", "pt": "Português", "nl": "Nederlands", "pl": "Polski",
    "el": "Ελληνικά", "ar": "العربية", "ko": "한국어", "vi": "Tiếng Việt",
    "auto": "Auto",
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
        self._remote: RemoteHostController | None = None
        settings.languageFavoritesChanged.connect(self.availableChanged)
        settings.languageModelsChanged.connect(self.availableChanged)
        settings.engineChanged.connect(lambda _engine: self.availableChanged.emit())
        settings.remoteHostFallbackLocalChanged.connect(
            lambda _fallback: self.availableChanged.emit()
        )
        state.stateChanged.connect(self._on_state_changed)
        self._log_startup_models()

    def _log_startup_models(self) -> None:
        catalog = load_catalog()
        problems = [_safe_catalog_problem(problem) for problem in catalog.problems[:3]]
        if catalog.problems:
            logging.getLogger("viska.languages").warning(
                "model catalog problems count=%d first_three=%s",
                len(catalog.problems), problems,
            )
        directory = models_dir(self._settings.models_dir_value())
        installed = installed_models(catalog, directory)
        favorites = self._settings.language_favorites_value()
        if not any(model.supports_language(code) for code in favorites for model in installed):
            logging.getLogger("viska.languages").info(
                "no available languages models_dir=%s installed_catalog_models=%d "
                "favorites=%s installed_languages=%s catalog_problems=%d first_three=%s",
                directory, len(installed), favorites,
                sorted({code for model in installed for code in model.languages}),
                len(catalog.problems), problems,
            )

    def set_remote(self, remote: RemoteHostController) -> None:
        self._remote = remote
        remote.languagesChanged.connect(self.availableChanged)
        self.availableChanged.emit()

    def _supports(self, code: str, installed: tuple[CatalogModel, ...]) -> bool:
        engine = self._settings.engine_value()
        if engine not in ("local", REMOTE_HOST_ENGINE_ID):
            return True
        local = any(model.supports_language(code) for model in installed)
        if engine == "local":
            return local
        served = self._remote.served_languages() if self._remote is not None else None
        if served is None:
            return True
        return code in served or (self._settings.remote_host_fallback_local_value() and local)

    def available_codes(self) -> list[str]:
        catalog = load_catalog()
        installed = installed_models(catalog, models_dir(self._settings.models_dir_value()))
        return [code for code in self._settings.language_favorites_value()
                if self._supports(code, installed)]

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
                 "available": self._supports(code, installed)}
                for code in ACTIVE_LANGUAGES]

    options = Property("QVariantList", _options, notify=availableChanged)  # type: ignore[arg-type]

    def _assignments(self) -> list[dict[str, object]]:
        """Which installed model dictates each rotation language.

        Mirrors ``DictationService.current_model``: an installed explicit
        assignment wins, otherwise the same automatic choice dictation makes.
        """
        from viska.core.models.controller import display_name

        catalog = load_catalog()
        directory = models_dir(self._settings.models_dir_value())
        result: list[dict[str, object]] = []
        installed = installed_models(catalog, directory)
        host_models = (self._remote.served_models() if self._remote is not None
                       and self._settings.engine_value() == REMOTE_HOST_ENGINE_ID else {})
        served = self._remote.served_languages() if self._remote is not None else None
        for code in self._settings.language_favorites_value():
            if not self._supports(code, installed):
                continue
            host_id = host_models.get(code)
            if host_id is None and served is not None and code in served:
                host_id = host_models.get("auto")
            if host_id is not None:
                host_model = catalog.by_id(host_id)
                result.append({
                    "code": code,
                    "name": LANGUAGE_NAMES.get(code, code),
                    "model": display_name(host_model) if host_model is not None else host_id,
                    "automatic": False,
                    "host": True,
                })
                continue
            mapped_id = self._settings.language_model_for(code)
            mapped = catalog.by_id(mapped_id) if mapped_id else None
            if not (mapped is not None and mapped.supports_language(code)
                    and is_installed(mapped, directory)):
                mapped = None
            model = mapped or select_model(
                catalog, directory,
                preferred_id=str(self._settings.modelId),
                language_hint=code, require_language=True,
            )
            result.append({
                "code": code,
                "name": LANGUAGE_NAMES.get(code, code),
                "model": display_name(model) if model is not None else "",
                "automatic": mapped is None,
                "host": False,
            })
        return result

    assignments = Property(
        "QVariantList", _assignments, notify=availableChanged  # type: ignore[arg-type]
    )

    def _uses_host(self) -> bool:
        return self._settings.engine_value() == REMOTE_HOST_ENGINE_ID

    usesHost = Property(bool, _uses_host, notify=availableChanged)

    def _host_languages(self) -> list[dict[str, object]]:
        """Languages the Remote GPU host serves, so they can join the rotation."""
        served = (self._remote.served_languages()
                  if self._remote is not None and self._uses_host() else None)
        if not served:
            return []
        favorites = self._settings.language_favorites_value()
        return [{"code": code, "name": LANGUAGE_NAMES[code], "favorite": code in favorites}
                for code in ACTIVE_LANGUAGES if code != "auto" and code in served]

    hostLanguages = Property(
        "QVariantList", _host_languages, notify=availableChanged  # type: ignore[arg-type]
    )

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
