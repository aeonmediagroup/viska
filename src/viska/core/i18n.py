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

Only the .ts sources are committed. A packaged app (frozen, or an installed
package whose read-only directory already holds the .qm files its installer
built) loads exactly those .qm files and never compiles at startup. A source run
compiles on demand (pyside6-lrelease ships with PySide6): next to the .ts when
that directory is writable, otherwise into a user cache directory named after
the content of the .ts files, so an older catalog can never win over a newer one.
"""

from __future__ import annotations

import hashlib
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


def uses_bundled_translations(i18n_dir: Path | None = None) -> bool:
    """True for a packaged app, whose shipped .qm files are the only catalogs used.

    That is a frozen build (macOS .app, Windows bundle), or an installed package
    (read-only, e.g. /opt/viska) whose installer already compiled a .qm for every
    .ts. A checkout is writable and compiles on demand instead, so a changed .ts
    is never shadowed by an old .qm that happens to sit next to it.
    """
    if getattr(sys, "frozen", False):
        return True
    directory = I18N_DIR if i18n_dir is None else i18n_dir
    if os.access(directory, os.W_OK):
        return False
    sources = {p.stem for p in directory.glob("viska_*.ts")} - {f"viska_{SOURCE_LANGUAGE}"}
    compiled = {p.stem for p in directory.glob("viska_*.qm")}
    return bool(compiled) and sources <= compiled


def _catalog_version(directory: Path) -> str:
    """A short fingerprint of every .ts: the cache directory is named after it."""
    digest = hashlib.sha256()
    for ts in sorted(directory.glob("viska_*.ts")):
        digest.update(ts.name.encode())
        digest.update(ts.read_bytes())
    return digest.hexdigest()[:16]


def qm_output_dir(i18n_dir: Path | None = None) -> Path:
    """Where compiled .qm files go: next to the .ts in a dev checkout, but
    system installs (/opt/viska, root-owned) are not writable — those
    compile into the user cache instead, in a directory named after the
    content of the .ts files. (Found on the first Kubuntu install: silent
    compile failure left the UI untranslated; and a cache shared between
    versions let an older catalog shadow a newer one.)"""
    source = I18N_DIR if i18n_dir is None else i18n_dir
    if uses_bundled_translations(source) or os.access(source, os.W_OK):
        return source
    return Path(platformdirs.user_cache_dir("viska")) / "i18n" / _catalog_version(source)


def _prune_cache(current: Path) -> None:
    """Drop cached catalogs of other versions (and the unversioned ones of older releases)."""
    root = current.parent
    try:
        for entry in root.iterdir():
            if entry == current:
                continue
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            elif entry.suffix == ".qm":
                entry.unlink(missing_ok=True)
    except OSError:
        pass  # a cache that cannot be tidied is harmless; it is never read


def available_languages(i18n_dir: Path | None = None) -> set[str]:
    """The source language plus every usable compiled .qm.

    A packaged app counts its own .qm only. Otherwise the package directory and
    this version's cache directory count.
    """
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
    bundled = uses_bundled_translations(directory)
    for ts in directory.glob("viska_*.ts"):
        if ts.stem == f"viska_{SOURCE_LANGUAGE}":
            continue  # the source language needs no .qm
        qm = out_dir / f"{ts.stem}.qm"
        if bundled:
            all_usable = qm.exists() and all_usable  # shipped as built, never recompiled
            continue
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
    if not bundled and out_dir != directory and out_dir.exists():
        _prune_cache(out_dir)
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
