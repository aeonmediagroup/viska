"""i18n plumbing: QTranslator lifecycle driven by the language setting.

English is the source language (no .qm needed); other languages load
`viska_<code>.qm` from src/viska/data/i18n/. "system" resolves from the
session locale and falls back to English when no translation is bundled.

Translation workflow (run from the repo root):
    pyside6-lupdate $(git ls-files 'src/viska/*.py' 'src/viska/**/*.py' \
        'src/viska/**/*.qml') \
        -ts src/viska/data/i18n/viska_en.ts -ts src/viska/data/i18n/viska_sv.ts \
        -ts src/viska/data/i18n/viska_de.ts -ts src/viska/data/i18n/viska_es.ts \
        -ts src/viska/data/i18n/viska_fr.ts -ts src/viska/data/i18n/viska_pt_BR.ts
    # translate in Qt Linguist or by editing the XML
Every UI language in settings.UI_LANGUAGES (except "system" and the English
source) has one viska_<code>.ts and must be listed on that command. The shared
terminology is in docs/i18n/GLOSSARY.md.

Only the .ts sources are committed; .qm files are compiled on demand at
startup (pyside6-lrelease ships with PySide6), so a fresh checkout heals
itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import platformdirs
from PySide6.QtCore import QCoreApplication, QLocale, QObject, QTranslator, Signal

from viska.core.settings import SettingsService

SOURCE_LANGUAGE = "en"

I18N_DIR = Path(__file__).parent.parent / "data" / "i18n"


def qm_output_dir(i18n_dir: Path | None = None) -> Path:
    """Where compiled .qm files go: next to the .ts in a dev checkout, but
    system installs (/opt/viska, root-owned) are not writable — those
    compile into the user cache instead. (Found on the first Kubuntu
    install: silent compile failure left the UI untranslated.)"""
    source = I18N_DIR if i18n_dir is None else i18n_dir
    if os.access(source, os.W_OK):
        return source
    return Path(platformdirs.user_cache_dir("viska")) / "i18n"


def available_languages(i18n_dir: Path | None = None) -> set[str]:
    """The source language plus every compiled .qm (package or cache dir)."""
    directory = I18N_DIR if i18n_dir is None else i18n_dir
    found = {p.stem.removeprefix("viska_") for p in directory.glob("viska_*.qm")}
    out_dir = qm_output_dir(directory)
    if out_dir != directory and out_dir.exists():
        found |= {p.stem.removeprefix("viska_") for p in out_dir.glob("viska_*.qm")}
    return {SOURCE_LANGUAGE, *found}


def _find_lrelease() -> str | None:
    found = shutil.which("pyside6-lrelease")
    if found:
        return found
    # Tests and `viska` launched by absolute path miss the environment's script
    # directory on PATH.  On POSIX the wrapper is beside the interpreter in a
    # venv; a system Windows interpreter installs it under Scripts with .exe.
    executable_dir = Path(sys.executable).parent
    candidates = (
        executable_dir / "pyside6-lrelease",
        executable_dir / "pyside6-lrelease.exe",
        executable_dir / "Scripts" / "pyside6-lrelease.exe",
    )
    return next((str(candidate) for candidate in candidates if candidate.exists()), None)


def compile_translations(i18n_dir: Path | None = None) -> bool:
    """Compile any missing or stale .qm from its .ts; True if all are usable.

    Output lands in qm_output_dir() — the package dir when writable,
    otherwise the user cache."""
    directory = I18N_DIR if i18n_dir is None else i18n_dir
    out_dir = qm_output_dir(directory)
    all_usable = True
    for ts in directory.glob("viska_*.ts"):
        if ts.stem == f"viska_{SOURCE_LANGUAGE}":
            continue  # the source language needs no .qm
        qm = out_dir / f"{ts.stem}.qm"
        if qm.exists() and qm.stat().st_mtime >= ts.stat().st_mtime:
            continue
        lrelease = _find_lrelease()
        if lrelease is None:
            all_usable = qm.exists() and all_usable
            continue
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            result = subprocess.run(  # noqa: S603 — fixed binary, repo-controlled args
                [lrelease, str(ts), "-qm", str(qm)], capture_output=True, check=False
            )
            all_usable = (result.returncode == 0 or qm.exists()) and all_usable
        except OSError:
            all_usable = qm.exists() and all_usable
    return all_usable


def system_language_code(locale: QLocale) -> str:
    """The bundled-language code for a system locale.

    The language part decides ("de_AT" -> "de", "fr_CA" -> "fr", "es_MX" ->
    "es"); Portuguese always maps to "pt_BR", the only Portuguese we ship, so
    "pt_PT" gets the closest available translation. "C" or empty locales
    yield "C", which no translation matches (-> English)."""
    name = locale.name().replace("-", "_").split(".")[0].split("@")[0]
    language = name.split("_")[0]
    return "pt_BR" if language.lower() == "pt" else language.lower()


def resolve_language(
    setting: str,
    i18n_dir: Path | None = None,
    system_locale: QLocale | None = None,
) -> str:
    """Map the language setting to a loadable language code."""
    code = setting
    if setting == "system":
        locale = QLocale.system() if system_locale is None else system_locale
        code = system_language_code(locale)
    if code in available_languages(i18n_dir):
        return code
    return SOURCE_LANGUAGE


class TranslationManager(QObject):
    """Installs/removes the app translator when the language setting changes."""

    languageChanged = Signal(str)  # effective language code, e.g. "en", "sv"

    def __init__(
        self,
        settings: SettingsService,
        app: QCoreApplication,
        i18n_dir: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._app = app
        self._settings = settings
        self._dir = I18N_DIR if i18n_dir is None else i18n_dir
        self._translator: QTranslator | None = None
        self._current = SOURCE_LANGUAGE
        compile_translations(self._dir)  # .qm is built from .ts, not committed
        self._apply(initial=True)
        settings.languageChanged.connect(self._on_setting_changed)

    @property
    def current(self) -> str:
        return self._current

    def _on_setting_changed(self) -> None:
        self._apply()

    def _apply(self, initial: bool = False) -> None:
        code = resolve_language(cast(str, self._settings.language), self._dir)
        if code == self._current and not initial:
            return
        if self._translator is not None:
            self._app.removeTranslator(self._translator)
            self._translator = None
        if code != SOURCE_LANGUAGE:
            translator = QTranslator(self)
            loaded = translator.load(f"viska_{code}", str(qm_output_dir(self._dir)))
            if not loaded:
                loaded = translator.load(f"viska_{code}", str(self._dir))
            if loaded:
                self._app.installTranslator(translator)
                self._translator = translator
            else:
                code = SOURCE_LANGUAGE
        changed = code != self._current
        self._current = code
        if changed and not initial:
            self.languageChanged.emit(code)
