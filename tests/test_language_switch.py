"""S5-8: language switching — mapping resolution, settings, tray indicator."""

import pytest

np = pytest.importorskip("numpy")

from test_dictation import FAKE_MODEL, FakeEngine, FakeRecorder  # noqa: E402

import viska.core.dictation as dictation_mod  # noqa: E402
from viska.core.dictation import DictationService  # noqa: E402
from viska.core.models.catalog import CatalogModel, ModelLicense  # noqa: E402
from viska.core.settings import SettingsService  # noqa: E402
from viska.core.state import AppController  # noqa: E402
from viska.tray import TrayIcon, make_tray_icon  # noqa: E402

SV_MODEL = FAKE_MODEL  # languages=("sv",), id "fake-model"
EN_MODEL = CatalogModel(
    id="fake-en", name="Fake EN", engine="whispercpp", format="ggml",
    languages=("en",), tier="tiny", recommended=False,
    url="https://example.org/en.bin", sha256="1" * 64, size_bytes=1,
    license=ModelLicense("MIT", ""),
)


class FakeCatalog:
    def __init__(self, models):
        self.models = tuple(models)

    def by_id(self, mid):
        return next((m for m in self.models if m.id == mid), None)


@pytest.fixture
def mapped_service(qapp, tmp_path, monkeypatch):
    import viska.core.engines.whispercpp as wcpp

    FakeEngine.instances = []
    FakeEngine.fail_with = None
    monkeypatch.setattr(wcpp, "WhisperCppEngine", FakeEngine)
    catalog = FakeCatalog([SV_MODEL, EN_MODEL])
    monkeypatch.setattr(dictation_mod, "load_catalog", lambda: catalog)
    monkeypatch.setattr(dictation_mod, "is_installed", lambda m, d: True)
    monkeypatch.setattr(dictation_mod, "select_model", lambda *a, **kw: SV_MODEL)

    settings = SettingsService(tmp_path / "config.json")
    settings.vadEnabled = False
    settings.set_language_model("sv", "fake-model")
    settings.set_language_model("en", "fake-en")
    controller = AppController()
    svc = DictationService(controller, settings)
    svc._recorder = FakeRecorder()
    yield svc, controller, settings
    svc.shutdown()


class TestMappingResolution:
    def test_active_language_picks_mapped_model(self, mapped_service) -> None:
        svc, _, settings = mapped_service
        assert settings.activeLanguage == "sv"
        assert svc.current_model().id == "fake-model"
        settings.activeLanguage = "en"
        assert svc.current_model().id == "fake-en"

    def test_transcription_language_follows_toggle(self, mapped_service, qtbot) -> None:
        svc, controller, settings = mapped_service
        settings.activeLanguage = "en"
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert FakeEngine.instances[-1].language == "en"

    def test_explicit_hint_overrides_toggle(self, mapped_service) -> None:
        svc, _, settings = mapped_service
        settings.languageHint = "de"
        assert svc.transcription_language() == "de"
        settings.languageHint = "auto"
        assert svc.transcription_language() == "sv"

    def test_model_status_signal_on_switch(self, mapped_service, qtbot) -> None:
        svc, _, settings = mapped_service
        with qtbot.waitSignal(svc.modelStatusChanged, timeout=1000):
            settings.activeLanguage = "en"


class TestSettingsMapping:
    def test_mapping_persists(self, qapp, tmp_path) -> None:
        first = SettingsService(tmp_path / "config.json")
        first.set_language_model("sv", "model-a")
        first.activeLanguage = "en"
        second = SettingsService(tmp_path / "config.json")
        assert second.language_model_for("sv") == "model-a"
        assert second.activeLanguage == "en"

    def test_bad_mapping_json_rejected(self, qapp, tmp_path) -> None:
        import json

        path = tmp_path / "config.json"
        path.write_text(json.dumps({"language_models": {"sv": 5}}))
        assert SettingsService(path).language_model_for("sv") == ""

    def test_clearing_a_slot(self, qapp, tmp_path) -> None:
        s = SettingsService(tmp_path / "config.json")
        s.set_language_model("sv", "x")
        s.set_language_model("sv", "")
        assert s.language_model_for("sv") == ""


class TestTrayIndicator:
    def test_icon_renders_language_codes(self, qapp) -> None:
        from viska.core.state import AppState

        for code in ("SV", "EN"):
            assert not make_tray_icon(AppState.IDLE, code).isNull()

    def test_menu_toggle_and_tooltip(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        tray = TrayIcon(AppController(), settings=settings)
        assert "Svenska" in tray.toolTip()
        texts = [a.text() for a in tray.contextMenu().actions() if not a.isSeparator()]
        assert any("Svenska" in t and "English" in t for t in texts)
        tray._toggle_language()
        assert settings.activeLanguage == "en"
        assert "English" in tray.toolTip()

    def test_second_mapping_updates_menu_without_restart(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("sv", "model-sv")
        tray = TrayIcon(AppController(), settings=settings)
        assert not tray._language_action.isVisible()
        settings.set_language_model("en", "model-en")
        assert tray._language_action.isVisible()
        assert "English" in tray._language_action.text()

    def test_without_settings_keeps_v_badge(self, qapp) -> None:
        tray = TrayIcon(AppController())
        assert "·" not in tray.toolTip()


class TestTrayProofreading:
    def test_switch_and_mode_follow_settings_both_ways(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")

        class Actions:
            def __init__(self) -> None:
                self.alternates = 0

            def toggle(self) -> None:
                pass

            def toggleAlternate(self) -> None:
                self.alternates += 1

        actions = Actions()
        tray = TrayIcon(AppController(), actions=actions, settings=settings)

        assert not tray._proofread_auto_action.isChecked()
        assert tray._alternate_action.text() == "Record with proofreading"
        tray._proofread_auto_action.setChecked(True)
        assert settings.proofreadAuto is True
        assert tray._alternate_action.text() == "Record without proofreading"

        tray._level_actions["intuitive"].trigger()
        assert settings.proofreadLevel == "intuitive"
        settings.proofreadLevel = "grammar"
        assert tray._level_actions["grammar"].isChecked()

        tray._alternate_action.trigger()
        assert actions.alternates == 1

    def test_language_submenu_lists_three_languages(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")

        from PySide6.QtCore import QObject, Signal

        class LanguageSource(QObject):
            availableChanged = Signal()

            def __init__(self) -> None:
                super().__init__()
                self.selected = ""

            def available_codes(self) -> list[str]:
                return ["sv", "en", "auto"]

            def select(self, code: str) -> None:
                self.selected = code

            def cycle(self) -> None:
                pass

        source = LanguageSource()
        tray = TrayIcon(AppController(), settings=settings, languages=source)
        names = [a.text() for a in tray._language_menu.actions()]
        assert names == ["Svenska", "English", "Automatic"]
        assert tray._language_menu_action.isVisible()
        tray._language_menu.actions()[2].trigger()
        assert source.selected == "auto"


class TestTrayNoAvailableLanguages:
    def _tray(self, tmp_path, codes):
        from PySide6.QtCore import QObject, Signal

        class Source(QObject):
            availableChanged = Signal()

            def available_codes(self) -> list[str]:
                return codes

            def select(self, code: str) -> None:
                pass

            def cycle(self) -> None:
                pass

        settings = SettingsService(tmp_path / "config.json")
        return TrayIcon(AppController(), settings=settings, languages=Source()), settings

    def test_empty_available_list_does_not_raise(self, qapp, tmp_path) -> None:
        tray, settings = self._tray(tmp_path, [])
        assert settings.active_language_value()
        assert tray._next_language() == settings.active_language_value()
        assert not tray._language_action.isVisible()
        assert not tray._language_menu_action.isVisible()
        assert tray._language_menu.actions() == []

    def test_single_language_hides_switch(self, qapp, tmp_path) -> None:
        tray, _ = self._tray(tmp_path, ["sv"])
        assert not tray._language_action.isVisible()
        assert not tray._language_menu_action.isVisible()

    def test_no_active_language_and_nothing_available(self, qapp, tmp_path) -> None:
        tray, settings = self._tray(tmp_path, [])
        tray._settings = None
        assert tray._next_language() == ""


class TestActiveModelAssignments:
    """The Models window summary: which model dictates each rotation language."""

    def _controller(self, qapp, tmp_path, monkeypatch, installed):
        import viska.core.languages as languages_mod
        import viska.core.models.registry as registry_mod

        catalog = FakeCatalog([SV_MODEL, EN_MODEL])
        catalog.problems = []
        monkeypatch.setattr(languages_mod, "load_catalog", lambda: catalog)
        monkeypatch.setattr(languages_mod, "installed_models",
                            lambda c, d: tuple(m for m in c.models if m.id in installed))
        monkeypatch.setattr(languages_mod, "is_installed", lambda m, d: m.id in installed)
        monkeypatch.setattr(registry_mod, "installed_models",
                            lambda c, d: tuple(m for m in c.models if m.id in installed))
        monkeypatch.setattr(registry_mod, "is_installed", lambda m, d: m.id in installed)
        settings = SettingsService(tmp_path / "config.json")
        return languages_mod.LanguageController(settings, AppController()), settings

    def test_lists_each_available_language_with_its_model(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        langs, settings = self._controller(
            qapp, tmp_path, monkeypatch, {"fake-model", "fake-en"})
        settings.set_language_model("en", "fake-en")
        rows = {row["code"]: row for row in langs.assignments}
        assert rows["sv"]["model"] == "Fake Model"
        assert rows["sv"]["automatic"] is True
        assert rows["en"]["model"] == "Fake EN"
        assert rows["en"]["automatic"] is False

    def test_language_without_installed_model_is_left_out(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        langs, _ = self._controller(qapp, tmp_path, monkeypatch, {"fake-model"})
        assert [row["code"] for row in langs.assignments] == ["sv"]
