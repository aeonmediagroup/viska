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
        model = recommend_model(catalog(), ram, ["sv"], gpu_kind="none")
        assert model is not None and model.id == expected

    def test_swedish_cuda_prefers_ct2(self) -> None:
        model = recommend_model(catalog(), 16, ["sv"], gpu_kind="cuda")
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
    def test_english_tiers(self, ram, expected, monkeypatch) -> None:
        # Where Cohere is not offered (e.g. Linux on ARM) English gets the Whisper tiers.
        import viska.core.onboarding as onboarding_mod

        monkeypatch.setattr(onboarding_mod, "current_platform", lambda: "linux-arm64")
        model = recommend_model(load_catalog(platform="linux-arm64"), ram, ["en"])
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
            lambda catalog, ram, languages, *a, **kw: seen.append(list(languages)) or None,
        )
        monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = OnboardingController(settings, downloads=manager, ui_language="en")
        try:
            controller.chooseDictationLanguages(["en", "sv", "de"])
            assert settings.language_favorites_value() == ["en", "sv", "de"]
            assert settings.activeLanguage == "en"
            assert seen[-1] == ["en", "sv", "de"]  # the whole set decides the model

            controller.chooseDictationLanguages(["en"])
            assert settings.language_favorites_value() == ["en"]
            assert seen[-1] == ["en"]
        finally:
            manager.shutdown()


class TestVerifiedCuda:
    """The CT2 model is only recommended when its CUDA runtime is verified."""

    @staticmethod
    def _accel(monkeypatch, state: str, backend: bool) -> None:
        import viska.core.gpu as gpu_mod
        from viska.core.gpu import AcceleratorStatus

        status = AcceleratorStatus("nvidia-cuda", state, "RTX", "560", backend)
        monkeypatch.setattr(gpu_mod, "detect_acceleration", lambda: status)

    def test_nvidia_without_runtime_gets_cpu_model(self, monkeypatch) -> None:
        self._accel(monkeypatch, "detected", False)
        model = recommend_model(catalog(), 16, ["sv"])
        assert model is not None and model.id == "kb-whisper-small-ggml-q5"

    def test_verified_runtime_gets_ct2(self, monkeypatch) -> None:
        self._accel(monkeypatch, "active", True)
        model = recommend_model(catalog(), 16, ["sv"])
        assert model is not None and model.id == "kb-whisper-small-ct2"

    def test_detection_error_falls_back_to_cpu(self, monkeypatch) -> None:
        import viska.core.gpu as gpu_mod

        def boom():
            raise RuntimeError("no driver")

        monkeypatch.setattr(gpu_mod, "detect_acceleration", boom)
        model = recommend_model(catalog(), 16, ["sv"])
        assert model is not None and model.id == "kb-whisper-small-ggml-q5"


class TestRetarget:
    """The wizard downloads on its first page; a later language choice follows."""

    @pytest.fixture
    def setup(self, qapp, tmp_path, monkeypatch):
        from PySide6.QtCore import QObject, Signal

        class FakeDownloads(QObject):
            progressChanged = Signal(str, int, int)
            stateChanged = Signal(str, str, str)
            downloadFailed = Signal(str, str)

            def __init__(self) -> None:
                super().__init__()
                self.enqueued: list[str] = []
                self.canceled: list[str] = []

            def enqueue(self, model) -> bool:
                self.enqueued.append(model.id)
                return True

            def cancel(self, model_id: str) -> None:
                self.canceled.append(model_id)

        import viska.core.onboarding as onboarding_mod

        models = {
            "sv": make_model("https://example.org/sv.bin", model_id="sv-model"),
            "en": make_model("https://example.org/en.bin", model_id="en-model"),
        }
        # Swedish alone gets the Swedish model; any other set the multilingual one.
        monkeypatch.setattr(
            onboarding_mod, "recommend_model",
            lambda catalog, ram, languages, *a, **kw: models[
                "sv" if list(languages) == ["sv"] else "en"],
        )
        monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        downloads = FakeDownloads()
        controller = OnboardingController(settings, downloads=downloads, ui_language="sv")
        return controller, downloads

    def test_running_download_follows_the_new_recommendation(self, setup) -> None:
        controller, downloads = setup
        controller.chooseDictationLanguages(["sv"])
        controller.startDownload()
        assert downloads.enqueued == ["sv-model"]
        controller.chooseDictationLanguages(["sv", "de"])
        assert downloads.canceled == ["sv-model"]
        assert downloads.enqueued == ["sv-model", "en-model"]
        assert controller.downloadState == "downloading"
        assert controller.progress == 0.0

    def test_same_recommendation_keeps_the_download(self, setup) -> None:
        controller, downloads = setup
        controller.startDownload()  # the Swedish interface starts from sv + en
        controller.chooseDictationLanguages(["sv", "en"])
        assert downloads.canceled == []
        assert downloads.enqueued == ["en-model"]

    def test_no_download_before_the_wizard_starts_one(self, setup) -> None:
        controller, downloads = setup
        controller.chooseDictationLanguages(["en"])
        assert downloads.enqueued == []
        assert controller.recommendedModelName == "Test"

    def test_interface_language_does_not_retarget(self, setup) -> None:
        controller, downloads = setup
        controller.startDownload()
        controller.chooseLanguage("en")
        assert downloads.canceled == []
        assert downloads.enqueued == ["en-model"]

    def test_initial_recommendation_follows_the_interface_defaults(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        import viska.core.onboarding as onboarding_mod

        seen: list[list[str]] = []
        monkeypatch.setattr(
            onboarding_mod, "recommend_model",
            lambda catalog, ram, languages, *a, **kw: seen.append(list(languages)) or None,
        )
        monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": tmp_path)
        for ui, expected in [("sv", ["sv", "en"]), ("en", ["en"]), ("de", ["de"]),
                             ("pt_BR", ["pt"]), ("pt", ["pt"]), ("ja", ["en"])]:
            manager = DownloadManager(tmp_path)
            try:
                OnboardingController(
                    SettingsService(tmp_path / f"{ui}.json"), downloads=manager, ui_language=ui)
            finally:
                manager.shutdown()
            assert seen[-1] == expected, ui

    def test_new_interface_languages_also_pick_the_dictation_language(self, setup) -> None:
        controller, _downloads = setup
        settings = controller._settings
        for code, dictation in (("de", "de"), ("es", "es"), ("fr", "fr"), ("pt_BR", "pt")):
            controller.chooseLanguage(code)
            assert settings.language == code
            assert settings.active_language_value() == dictation
