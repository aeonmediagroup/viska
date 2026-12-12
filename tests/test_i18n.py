"""S0-4: i18n — language resolution, translator lifecycle, sv completeness."""

import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QLocale

from viska.core.i18n import (
    I18N_DIR,
    TranslationManager,
    _find_lrelease,
    available_languages,
    compile_translations,
    resolve_language,
)
from viska.core.settings import UI_LANGUAGES, SettingsService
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
    @pytest.fixture(autouse=True)
    def compiled(self) -> None:
        compile_translations()  # .qm is built from .ts, not committed

    def test_explicit_codes(self) -> None:
        assert resolve_language("en") == "en"
        assert resolve_language("sv") == "sv"

    def test_unbundled_language_falls_back_to_english(self) -> None:
        assert resolve_language("ja") == "en"

    def test_system_swedish(self) -> None:
        assert resolve_language("system", system_locale=QLocale("sv_SE")) == "sv"

    def test_system_unbundled_locale(self) -> None:
        assert resolve_language("system", system_locale=QLocale("ja_JP")) == "en"

    def test_available_includes_every_ui_language(self) -> None:
        assert set(UI_LANGUAGES) - {"system"} <= available_languages()

    @pytest.fixture
    def bundled(self, tmp_path) -> Path:
        for code in ("sv", "de", "es", "fr", "pt_BR"):
            (tmp_path / f"viska_{code}.qm").touch()
        return tmp_path

    @pytest.mark.parametrize(
        ("locale_name", "expected"),
        [
            ("sv_SE", "sv"),
            ("de_DE", "de"),
            ("de_AT", "de"),
            ("de_CH", "de"),
            ("es_ES", "es"),
            ("es_MX", "es"),
            ("fr_FR", "fr"),
            ("fr_CA", "fr"),
            ("pt_BR", "pt_BR"),
            ("pt-BR", "pt_BR"),
            ("pt_PT", "pt_BR"),
            ("pt", "pt_BR"),
            ("en_US", "en"),
            ("en_GB", "en"),
        ],
    )
    def test_system_region_variants_map_to_bundled_language(
        self, bundled, locale_name, expected
    ) -> None:
        assert (
            resolve_language("system", bundled, system_locale=QLocale(locale_name)) == expected
        )

    @pytest.mark.parametrize("locale_name", ["ja_JP", "zh_CN", "it_IT", "nb_NO", "C", "xx_YY"])
    def test_system_unknown_locale_falls_back_to_english(self, bundled, locale_name) -> None:
        assert resolve_language("system", bundled, system_locale=QLocale(locale_name)) == "en"

    @pytest.mark.parametrize("code", ["sv", "de", "es", "fr", "pt_BR", "en"])
    def test_explicit_ui_language_is_used_as_is(self, bundled, code) -> None:
        assert resolve_language(code, bundled) == code

    def test_missing_translation_falls_back_to_english(self, tmp_path) -> None:
        (tmp_path / "viska_sv.qm").touch()
        assert resolve_language("de", tmp_path) == "en"
        assert resolve_language("system", tmp_path, system_locale=QLocale("de_DE")) == "en"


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


TRANSLATED_LANGUAGES = [code for code in UI_LANGUAGES if code not in ("system", "en")]
PLACEHOLDER = re.compile(r"%(?:L?\d+|n)")
HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")


def translated_messages(code: str) -> list[tuple[str, ET.Element]]:
    tree = ET.parse(I18N_DIR / f"viska_{code}.ts")
    return [
        (message.findtext("source") or "", message.find("translation"))  # type: ignore[misc]
        for message in tree.getroot().iter("message")
    ]


@pytest.mark.parametrize("code", TRANSLATED_LANGUAGES)
def test_translation_is_complete(code: str) -> None:
    """CLAUDE.md: complete translations before a milestone ships — enforced here."""
    messages = translated_messages(code)
    assert messages, f"viska_{code}.ts has no messages — regenerate with pyside6-lupdate"
    for source, translation in messages:
        assert translation is not None, f"missing <translation> for {source!r}"
        if translation.get("type") == "vanished":
            continue
        assert translation.get("type") != "unfinished", f"{code}: untranslated: {source!r}"
        assert (translation.text or "").strip(), f"{code}: empty translation for {source!r}"


@pytest.mark.parametrize("code", TRANSLATED_LANGUAGES)
def test_translation_keeps_placeholders_and_markup(code: str) -> None:
    for source, translation in translated_messages(code):
        if translation.get("type") == "vanished":
            continue
        text = translation.text or ""
        assert sorted(PLACEHOLDER.findall(text)) == sorted(PLACEHOLDER.findall(source)), (
            f"{code}: placeholders differ: {source!r} -> {text!r}"
        )
        assert sorted(HTML_TAG.findall(text)) == sorted(HTML_TAG.findall(source)), (
            f"{code}: HTML tags differ: {source!r} -> {text!r}"
        )
        assert text.count("\n") == source.count("\n"), (
            f"{code}: line breaks differ: {source!r} -> {text!r}"
        )


@pytest.mark.parametrize("code", TRANSLATED_LANGUAGES)
def test_plural_messages_have_every_form(code: str) -> None:
    root = ET.parse(I18N_DIR / f"viska_{code}.ts").getroot()
    for message in root.iter("message"):
        if message.get("numerus") != "yes":
            continue
        forms = [form.text or "" for form in message.iter("numerusform")]
        assert forms and all(form.strip() for form in forms), (
            f"{code}: incomplete plural forms for {message.findtext('source')!r}"
        )


@pytest.mark.parametrize("code", TRANSLATED_LANGUAGES)
def test_translation_compiles(code: str, tmp_path) -> None:
    shutil.copy(I18N_DIR / f"viska_{code}.ts", tmp_path / f"viska_{code}.ts")
    assert compile_translations(tmp_path)
    assert (tmp_path / f"viska_{code}.qm").stat().st_size > 0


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


def test_length_report_flags_only_much_longer_translations(tmp_path) -> None:
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "i18n_length_report", Path(__file__).parents[1] / "scripts" / "i18n_length_report.py"
    )
    assert spec is not None and spec.loader is not None
    report = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = report  # dataclasses resolve their module by name
    spec.loader.exec_module(report)

    ts = tmp_path / "viska_de.ts"
    ts.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n<TS version="2.1" language="de">\n'
        "<context><name>X</name>\n"
        "<message><source>Quit</source><translation>Beenden und schließen</translation></message>\n"
        "<message><source>Open</source><translation>Öffnen</translation></message>\n"
        f"<message><source>{'a' * 50}</source><translation>{'b' * 65}</translation></message>\n"
        '<message><source>Skip</source><translation type="unfinished"></translation></message>\n'
        "</context></TS>\n"
    )
    flagged = report.long_messages(ts)
    # "Quit" (+16 chars, +400 %) is flagged; "Open" is short; the 50-character text only
    # grows 30 % and unfinished entries are ignored.
    assert [item.source for item in flagged] == ["Quit"]


@pytest.mark.parametrize("code", UI_LANGUAGES)
def test_every_ui_language_persists_in_settings(tmp_path, code: str) -> None:
    path = tmp_path / "config.json"
    SettingsService(path).language = code
    assert SettingsService(path).language == code


def test_unknown_saved_ui_language_resets_to_system(tmp_path) -> None:
    path = tmp_path / "config.json"
    SettingsService(path).language = "sv"
    text = path.read_text().replace('"language": "sv"', '"language": "xx"')
    path.write_text(text)
    assert SettingsService(path).language == "system"


def test_language_picker_lists_every_ui_language() -> None:
    qml = (Path(__file__).parents[1] / "src" / "viska" / "ui" / "Main.qml").read_text()
    for code in UI_LANGUAGES:
        if code != "system":
            assert f'value: "{code}"' in qml, f"{code} missing from the language picker"
