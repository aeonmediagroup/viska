"""S1-7: onboarding — RAM probe, recommendation, wizard download flow."""

import threading
from http.server import ThreadingHTTPServer

import pytest
from test_downloader import CONTENT, RangeHandler, make_model

from viska.core.models.catalog import load_catalog
from viska.core.models.downloader import DownloadManager
from viska.core.onboarding import OnboardingController, recommend_model
from viska.core.settings import SettingsService
from viska.core.sysinfo import system_ram_gb


def catalog():
    return load_catalog(user_path=None)


class TestSysinfo:
    def test_ram_probe_returns_positive(self) -> None:
        assert system_ram_gb() > 0


class TestRecommendation:
    @pytest.mark.parametrize(
        ("ram", "expected"),
        [
            (2, "kb-whisper-tiny-ggml-q5"),
            (6, "kb-whisper-base-ggml-q5"),
            (8, "kb-whisper-small-ggml-q5"),
            (32, "kb-whisper-small-ggml-q5"),
        ],
    )
    def test_swedish_tiers(self, ram, expected) -> None:
        model = recommend_model(catalog(), ram, "sv", gpu_kind="none")
        assert model is not None and model.id == expected

    def test_swedish_cuda_prefers_ct2(self) -> None:
        model = recommend_model(catalog(), 16, "sv", gpu_kind="cuda")
        assert model is not None and model.id == "kb-whisper-small-ct2"

    @pytest.mark.parametrize(
        ("ram", "expected"),
        [
            (2, "whisper-tiny-ggml-q5"),
            (6, "whisper-base-ggml-q5"),
            (12, "whisper-small-ggml-q5"),
            (32, "whisper-large-v3-turbo-ggml-q5"),
        ],
    )
    def test_english_tiers(self, ram, expected) -> None:
        model = recommend_model(catalog(), ram, "en")
        assert model is not None and model.id == expected


@pytest.fixture
def wizard(qapp, tmp_path, monkeypatch):
    """Controller whose recommendation points at a local test server."""
    RangeHandler.content = CONTENT
    RangeHandler.honor_range = True
    RangeHandler.slow = False
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}/model.bin"
    fake = make_model(url, model_id="onboard-model")

    import viska.core.onboarding as onboarding_mod

    monkeypatch.setattr(onboarding_mod, "recommend_model", lambda *a, **kw: fake)
    monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": tmp_path)
    settings = SettingsService(tmp_path / "config.json")
    manager = DownloadManager(tmp_path)
    controller = OnboardingController(settings, downloads=manager, ui_language="sv")
    yield controller, settings
    manager.shutdown()
    httpd.shutdown()


class TestWizardFlow:
    def test_download_to_done(self, wizard, qtbot) -> None:
        controller, settings = wizard
        assert controller.recommendedModelName == "Test"
        assert not controller.modelInstalled
        with qtbot.waitSignal(
            controller.stateChanged,
            timeout=15000,
            check_params_cb=lambda state: state == "done",
        ):
            controller.startDownload()
        assert controller.modelInstalled
        assert controller.progress == 1.0

    def test_finish_marks_onboarding_done(self, wizard) -> None:
        controller, settings = wizard
        assert not settings.onboardingDone
        controller.finish()
        assert settings.onboardingDone

    def test_choose_language_sets_setting(self, qapp, tmp_path, monkeypatch) -> None:
        fake = make_model("https://example.org/model.bin", model_id="onboard-model")

        import viska.core.onboarding as onboarding_mod

        monkeypatch.setattr(onboarding_mod, "recommend_model", lambda *a, **kw: fake)
        monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = OnboardingController(settings, downloads=manager, ui_language="sv")
        settings.activeLanguage = "en"
        try:
            controller.chooseLanguage("sv")
            assert settings.language == "sv"
            assert settings.activeLanguage == "sv"
        finally:
            manager.shutdown()

    def test_start_when_installed_jumps_to_done(self, wizard, qtbot) -> None:
        controller, settings = wizard
        with qtbot.waitSignal(controller.stateChanged, timeout=15000,
                              check_params_cb=lambda s: s == "done"):
            controller.startDownload()
        with qtbot.waitSignal(controller.stateChanged, timeout=1000,
                              check_params_cb=lambda s: s == "done"):
            controller.startDownload()


class TestDictationLanguages:
    def test_chosen_languages_become_the_rotation(self, qapp, tmp_path, monkeypatch) -> None:
        import viska.core.onboarding as onboarding_mod

        seen: list[str] = []
        monkeypatch.setattr(
            onboarding_mod,
            "recommend_model",
            lambda catalog, ram, language, *a, **kw: seen.append(language) or None,
        )
        monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = OnboardingController(settings, downloads=manager, ui_language="en")
        try:
            controller.chooseDictationLanguages(["en", "sv", "de"])
            assert settings.language_favorites_value() == ["en", "sv", "de"]
            assert settings.activeLanguage == "en"
            assert seen[-1] == "sv"  # Swedish in the set → KB-Whisper recommendation

            controller.chooseDictationLanguages(["en"])
            assert settings.language_favorites_value() == ["en"]
            assert seen[-1] == "en"
        finally:
            manager.shutdown()
