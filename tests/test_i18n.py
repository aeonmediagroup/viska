"""S0-4: i18n — language resolution, translator lifecycle, sv completeness."""

import xml.etree.ElementTree as ET
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLocale

from viska.core.i18n import (
    I18N_DIR,
    TranslationManager,
    _find_lrelease,
    available_languages,
    compile_translations,
    resolve_language,
)
from viska.core.settings import SettingsService
from viska.core.state import AppController
from viska.tray import TrayIcon

MINI_TS = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="sv_SE">
<context><name>X</name>
<message><source>Hello</source><translation>Hej</translation></message>
</context>
</TS>
"""


def settings_with_language(tmp_path: Path, language: str) -> SettingsService:
    s = SettingsService(tmp_path / "config.json")
    s.language = language
    return s


def test_finds_windows_lrelease_outside_path(tmp_path, monkeypatch) -> None:
    python = tmp_path / "python.exe"
    lrelease = tmp_path / "Scripts" / "pyside6-lrelease.exe"
    lrelease.parent.mkdir()
    lrelease.touch()
    monkeypatch.setattr("viska.core.i18n.shutil.which", lambda _name: None)
    monkeypatch.setattr("viska.core.i18n.sys.executable", str(python))
    assert _find_lrelease() == str(lrelease)


class TestResolveLanguage:
    def test_explicit_codes(self) -> None:
        assert resolve_language("en") == "en"
        assert resolve_language("sv") == "sv"

    def test_unbundled_language_falls_back_to_english(self) -> None:
        assert resolve_language("de") == "en"

    def test_system_swedish(self) -> None:
        assert resolve_language("system", system_locale=QLocale("sv_SE")) == "sv"

    def test_system_other_locale(self) -> None:
        assert resolve_language("system", system_locale=QLocale("de_DE")) == "en"

    def test_available_includes_source_and_swedish(self) -> None:
        compile_translations()
        assert {"en", "sv"} <= available_languages()


class TestCompileTranslations:
    def test_compiles_missing_qm(self, tmp_path) -> None:
        (tmp_path / "viska_sv.ts").write_text(MINI_TS)
        assert compile_translations(tmp_path)
        assert (tmp_path / "viska_sv.qm").exists()

    def test_source_language_needs_no_qm(self, tmp_path) -> None:
        (tmp_path / "viska_en.ts").write_text(MINI_TS)
        assert compile_translations(tmp_path)
        assert not (tmp_path / "viska_en.qm").exists()


class TestTranslationManager:
    def test_swedish_installs_translator(self, qapp, tmp_path) -> None:
        settings = settings_with_language(tmp_path, "sv")
        manager = TranslationManager(settings, qapp)
        try:
            assert manager.current == "sv"
            assert QCoreApplication.translate("TrayIcon", "Quit") == "Avsluta"
            assert QCoreApplication.translate("Main", "Ready") == "Redo"
        finally:
            settings.language = "en"
        assert manager.current == "en"
        assert QCoreApplication.translate("TrayIcon", "Quit") == "Quit"

    def test_switch_emits_language_changed(self, qapp, qtbot, tmp_path) -> None:
        settings = settings_with_language(tmp_path, "en")
        manager = TranslationManager(settings, qapp)
        try:
            with qtbot.waitSignal(manager.languageChanged) as blocker:
                settings.language = "sv"
            assert blocker.args == ["sv"]
        finally:
            settings.language = "en"

    def test_custom_dir_round_trip(self, qapp, tmp_path) -> None:
        (tmp_path / "viska_sv.ts").write_text(MINI_TS)
        settings = settings_with_language(tmp_path, "sv")
        manager = TranslationManager(settings, qapp, i18n_dir=tmp_path)
        try:
            assert manager.current == "sv"
            assert QCoreApplication.translate("X", "Hello") == "Hej"
        finally:
            settings.language = "en"

    def test_tray_retranslates(self, qapp, tmp_path) -> None:
        settings = settings_with_language(tmp_path, "en")
        manager = TranslationManager(settings, qapp)
        tray = TrayIcon(AppController())
        try:
            settings.language = "sv"
            tray.retranslate()
            texts = [a.text() for a in tray.contextMenu().actions()
                     if not a.isSeparator() and a.isVisible()]
            assert texts == ["Vilar", "Starta diktering", "Visa fönstret", "Avsluta"]
        finally:
            settings.language = "en"
        tray.retranslate()
        assert manager.current == "en"


def test_swedish_translation_is_complete() -> None:
    """CLAUDE.md: complete Swedish before a milestone ships — enforced here."""
    tree = ET.parse(I18N_DIR / "viska_sv.ts")
    messages = list(tree.getroot().iter("message"))
    assert messages, "viska_sv.ts has no messages — regenerate with pyside6-lupdate"
    for message in messages:
        source = message.findtext("source")
        translation = message.find("translation")
        assert translation is not None, f"missing <translation> for {source!r}"
        assert translation.get("type") != "unfinished", f"untranslated: {source!r}"
        assert (translation.text or "").strip(), f"empty translation for {source!r}"


def test_proofread_prompt_editor_has_swedish_translation() -> None:
    tree = ET.parse(I18N_DIR / "viska_sv.ts")
    source = (
        "Prompt sent to the model. Editing this creates a custom prompt that replaces "
        "the bundled prompts for all levels:"
    )
    message = next(message for message in tree.getroot().iter("message")
                   if message.findtext("source") == source)
    assert message.findtext("translation") == (
        "Prompt som skickas till modellen. Om du redigerar den skapas en egen prompt som "
        "ersätter de medföljande prompterna för alla nivåer:"
    )
