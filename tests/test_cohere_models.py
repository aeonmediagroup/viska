"""Recommendation, assignment, the models controller and dictation for Cohere."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import viska.core.dictation as dictation_mod
import viska.core.models.catalog as catalog_mod
import viska.core.models.controller as controller_mod
import viska.core.models.registry as registry_mod
import viska.core.onboarding as onboarding_mod
import viska.core.runtimes as runtimes_mod
from viska.core.models.catalog import CatalogModel, load_catalog
from viska.core.models.controller import ModelsController, auto_assign_language, is_featured
from viska.core.models.registry import model_path
from viska.core.onboarding import recommend_model, recommended_cohere_id
from viska.core.settings import SettingsService

BIG = "cohere-transcribe-2-q8_0"
NANO = "cohere-transcribe-2-nano-q8_0"
NO_USER_CATALOG = Path("/nonexistent/models.user.json")


# -- recommendation -----------------------------------------------------------------------


class TestRecommendation:
    @pytest.mark.parametrize(
        ("ram", "platform", "cpus", "expected"),
        [
            (16, "darwin-arm64", 8, BIG),
            (16, "darwin-arm64", 4, BIG),  # Apple Silicon needs no core count
            (32, "linux-x86_64", 8, BIG),
            (32, "windows-x86_64", 16, BIG),
            (16, "linux-x86_64", 4, NANO),
            (15.9, "darwin-arm64", 10, NANO),
            (8, "darwin-arm64", 10, NANO),
            (4, "windows-x86_64", 2, NANO),
            (2, "linux-x86_64", 2, NANO),  # RAM gating is recommend_model's job
            (64, "linux-arm64", 32, ""),  # not offered there
            (64, "darwin-x86_64", 32, ""),
            (64, "", 32, ""),
        ],
    )
    def test_recommended_cohere_id(
        self, ram: float, platform: str, cpus: int, expected: str
    ) -> None:
        assert recommended_cohere_id(ram, platform, cpus) == expected

    @pytest.fixture
    def host(self, monkeypatch: pytest.MonkeyPatch):
        def apply(platform: str, cpus: int) -> Any:
            monkeypatch.setattr(onboarding_mod, "current_platform", lambda: platform)
            monkeypatch.setattr(onboarding_mod.os, "cpu_count", lambda: cpus)
            return load_catalog(user_path=NO_USER_CATALOG, platform=platform)

        return apply

    def test_english_ui_gets_cohere_by_ram(self, host: Any) -> None:
        catalog = host("darwin-arm64", 10)
        big = recommend_model(catalog, 16, ["en"], gpu_kind="none")
        small = recommend_model(catalog, 8, ["en"], gpu_kind="none")
        assert big is not None and big.id == BIG
        assert small is not None and small.id == NANO
        assert recommend_model(catalog, 4, ["de"], gpu_kind="none").id == NANO

    @pytest.mark.parametrize(
        ("languages", "ram", "expected"),
        [
            # Swedish alone: the Swedish specialist, by today's RAM ladder.
            (["sv"], 2, "kb-whisper-tiny-ggml-q5"),
            (["sv"], 6, "kb-whisper-base-ggml-q5"),
            (["sv"], 32, "kb-whisper-small-ggml-q5"),
            # Swedish together with anything else, or automatic: multilingual Whisper.
            (["sv", "de"], 2, "kb-whisper-tiny-ggml-q5"),
            (["sv", "de"], 32, "kb-whisper-small-ggml-q5"),
            (["sv", "en"], 12, "kb-whisper-small-ggml-q5"),
            (["de", "sv"], 6, "whisper-base-ggml-q5"),
            (["sv", "auto"], 32, "whisper-large-v3-turbo-ggml-q5"),
            # No Swedish, everything inside Cohere's languages, enough RAM: Cohere.
            (["de"], 3.9, "whisper-tiny-ggml-q5"),
            (["de"], 16, BIG),
            (["pt"], 16, BIG),
            (["pt"], 8, NANO),
            (["en"], 2, "whisper-tiny-ggml-q5"),
            (["en"], 32, BIG),
            (["en", "fr", "es"], 8, NANO),
            # Russian and automatic detection are not Cohere languages.
            (["de", "ru"], 32, "whisper-large-v3-turbo-ggml-q5"),
            (["ru"], 8, "whisper-small-ggml-q5"),
            (["auto"], 32, "whisper-large-v3-turbo-ggml-q5"),
            (["auto"], 2, "whisper-tiny-ggml-q5"),
            (["de", "auto"], 8, "whisper-small-ggml-q5"),
        ],
    )
    def test_recommendation_follows_all_chosen_languages(
        self, host: Any, languages: list[str], ram: float, expected: str
    ) -> None:
        catalog = host("darwin-arm64", 10)
        model = recommend_model(catalog, ram, languages, gpu_kind="none")
        assert model is not None and model.id == expected

    def test_a_single_code_is_not_split_into_letters(self, host: Any) -> None:
        catalog = host("darwin-arm64", 10)
        model = recommend_model(catalog, 8, "sv", gpu_kind="none")  # type: ignore[arg-type]
        assert model is not None and model.id == "kb-whisper-small-ggml-q5"

    def test_cohere_only_where_the_platform_offers_it(self, host: Any) -> None:
        catalog = host("linux-arm64", 8)
        model = recommend_model(catalog, 32, ["de"], gpu_kind="none")
        assert model is not None and model.id == "whisper-large-v3-turbo-ggml-q5"

    def test_cuda_only_changes_the_swedish_specialist(self, host: Any) -> None:
        catalog = host("linux-x86_64", 4)
        sv = recommend_model(catalog, 16, ["sv"], gpu_kind="cuda")
        swedish_first = recommend_model(catalog, 16, ["sv", "de"], gpu_kind="cuda")
        german_first = recommend_model(catalog, 16, ["de", "sv"], gpu_kind="cuda")
        assert sv is not None and sv.id == "kb-whisper-small-ct2"
        assert swedish_first is not None and swedish_first.id == "kb-whisper-small-ct2"
        assert german_first is not None and german_first.id == "whisper-large-v3-turbo-ggml-q5"

    def test_too_little_ram_keeps_whisper(self, host: Any) -> None:
        catalog = host("darwin-arm64", 10)
        model = recommend_model(catalog, 3.9, ["en"], gpu_kind="none")
        assert model is not None and model.id == "whisper-tiny-ggml-q5"

    def test_swedish_ui_keeps_kb_whisper(self, host: Any) -> None:
        catalog = host("darwin-arm64", 10)
        model = recommend_model(catalog, 16, ["sv"], gpu_kind="none")
        assert model is not None and model.id == "kb-whisper-small-ggml-q5"

    def test_unsupported_platform_keeps_whisper(self, host: Any) -> None:
        catalog = host("linux-arm64", 8)
        model = recommend_model(catalog, 32, ["en"], gpu_kind="none")
        assert model is not None and model.id == "whisper-large-v3-turbo-ggml-q5"

    def test_cohere_missing_from_the_catalog_keeps_whisper(self, host: Any) -> None:
        host("darwin-arm64", 10)
        trimmed = catalog_mod.Catalog(
            models=tuple(m for m in load_catalog(
                user_path=NO_USER_CATALOG, platform="darwin-arm64").models
                if m.engine != "cohere"),
            problems=())
        model = recommend_model(trimmed, 32, ["en"], gpu_kind="none")
        assert model is not None and model.engine == "whispercpp"


# -- assignment ---------------------------------------------------------------------------


@pytest.fixture
def cohere_catalog() -> catalog_mod.Catalog:
    return load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")


@pytest.fixture
def settings(qapp, tmp_path: Path) -> SettingsService:
    return SettingsService(tmp_path / "config.json")


class TestAssignment:
    def test_replaces_whisper_for_favourites_and_fills_empty_slots(
        self, settings, cohere_catalog, caplog
    ) -> None:
        settings.setLanguageFavorite("fr", True)
        settings.set_language_model("en", "whisper-large-v3-turbo-ggml-q5")  # whispercpp
        settings.set_language_model("fr", "kb-whisper-small-ct2")  # fasterwhisper
        settings.set_language_model("de", "whisper-medium-ggml-q5")  # not a favourite
        settings.set_language_model("sv", "kb-whisper-small-ggml-q5")
        model = cohere_catalog.by_id(BIG)
        assert model is not None
        with caplog.at_level(logging.INFO, logger="viska.models"):
            auto_assign_language(settings, model, cohere_catalog)
        assert settings.language_model_for("en") == BIG
        assert settings.language_model_for("fr") == BIG
        assert settings.language_model_for("de") == "whisper-medium-ggml-q5"  # kept
        for code in ("es", "ja", "zh", "ko", "ar", "vi", "pl"):
            assert settings.language_model_for(code) == BIG  # empty slots are filled
        assert settings.language_model_for("sv") == "kb-whisper-small-ggml-q5"
        for code in ("ru", "auto"):
            assert settings.language_model_for(code) == ""
        line = next(r.getMessage() for r in caplog.records
                    if r.getMessage().startswith("cohere_assigned"))
        assert line.startswith(f"cohere_assigned model={BIG} languages=")
        assert "sv" not in line.split("languages=")[1].split(",")
        assert "de" not in line.split("languages=")[1].split(",")

    def test_keeps_a_non_whisper_assignment_for_a_favourite(
        self, settings, cohere_catalog
    ) -> None:
        settings.set_language_model("en", NANO)  # another Cohere model
        big = cohere_catalog.by_id(BIG)
        assert big is not None
        auto_assign_language(settings, big, cohere_catalog)
        assert settings.language_model_for("en") == NANO

    def test_replaces_an_assignment_missing_from_the_catalog(
        self, settings, cohere_catalog
    ) -> None:
        settings.set_language_model("en", "model-that-was-removed")
        big = cohere_catalog.by_id(BIG)
        assert big is not None
        auto_assign_language(settings, big, cohere_catalog)
        assert settings.language_model_for("en") == BIG

    def test_whisper_models_still_assign_as_before(self, settings, cohere_catalog) -> None:
        kb = cohere_catalog.by_id("kb-whisper-small-ggml-q5")
        assert kb is not None
        auto_assign_language(settings, kb, cohere_catalog)
        assert settings.language_model_for("sv") == kb.id
        assert settings.language_model_for("en") == ""


# -- models controller --------------------------------------------------------------------


class FakeDownloads:
    """Just enough of DownloadManager for the controller."""

    def __init__(self) -> None:
        from PySide6.QtCore import QObject, Signal

        class Signals(QObject):
            progressChanged = Signal(str, "qint64", "qint64")
            stateChanged = Signal(str, str, str)
            downloadFinished = Signal(str)
            downloadFailed = Signal(str, str)

        self.signals = Signals()
        for name in ("progressChanged", "stateChanged", "downloadFinished", "downloadFailed"):
            setattr(self, name, getattr(self.signals, name))
        self.enqueued: list[str] = []

    def enqueue(self, model: CatalogModel) -> bool:
        self.enqueued.append(model.id)
        return True

    def cancel(self, model_id: str) -> None:
        pass


@pytest.fixture
def host_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """This computer is an Apple Silicon Mac with 16 GB, whatever runs the test."""
    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(catalog_mod, "current_platform", lambda: "darwin-arm64")
    monkeypatch.setattr(runtimes_mod, "current_platform", lambda: "darwin-arm64")
    monkeypatch.setattr(runtimes_mod, "cpu_flags", lambda: frozenset())
    monkeypatch.setattr(controller_mod, "current_platform", lambda: "darwin-arm64")
    monkeypatch.setattr(controller_mod, "system_ram_gb", lambda: 16.0)
    monkeypatch.setattr(controller_mod.os, "cpu_count", lambda: 10)
    monkeypatch.setattr(controller_mod, "models_dir", lambda override="": models)
    # The 2 GB weights are replaced by marker files: installed means "the file exists".
    monkeypatch.setattr(controller_mod, "is_installed",
                        lambda m, d: model_path(m, d).exists())
    return models


def _make_controller(settings: SettingsService, downloads: Any) -> ModelsController:
    return ModelsController(settings, downloads)


class TestModelsController:
    def test_recommendation_property_and_row_keys(self, host_env, settings) -> None:
        downloads = FakeDownloads()
        controller = _make_controller(settings, downloads)
        assert controller.recommendedCohereId == BIG
        rows = {row["id"]: row for row in controller.rows}
        assert rows[BIG]["recommendedHere"] is True
        assert rows[NANO]["recommendedHere"] is False
        assert rows[BIG]["vocabulary"] is False and rows[NANO]["vocabulary"] is False
        whisper = rows["whisper-large-v3-turbo-ggml-q5"]
        assert whisper["vocabulary"] is True and whisper["recommendedHere"] is False
        assert rows[BIG]["featured"] is True  # "en" is a favourite
        assert rows[BIG]["languages"][0] == "en" and rows[BIG]["group"] == "multi"

    def test_badge_goes_to_cohere_and_whisper_keeps_what_cohere_cannot_do(
        self, host_env, settings
    ) -> None:
        settings.setLanguageFavorite("ru", True)
        rows = {row["id"]: row for row in _make_controller(settings, FakeDownloads()).rows}
        assert rows[BIG]["recommendedLabel"] == "Recommended for this computer"
        assert rows[NANO]["recommendedLabel"] == ""
        # English now goes to Cohere; Swedish and Russian stay with Whisper.
        assert rows["whisper-small-en-ggml-q5"]["recommendedLabel"] == ""
        assert rows["kb-whisper-small-ggml-q5"]["recommendedLabel"] == "Recommended for Swedish"
        assert (rows["whisper-large-v3-turbo-ggml-q5"]["recommendedLabel"]
                == "Recommended for other languages")

    def test_no_multilingual_whisper_badge_when_cohere_covers_the_languages(
        self, host_env, settings
    ) -> None:
        settings.setLanguageFavorite("fr", True)
        rows = {row["id"]: row for row in _make_controller(settings, FakeDownloads()).rows}
        assert rows["whisper-large-v3-turbo-ggml-q5"]["recommendedLabel"] == ""

    @pytest.mark.parametrize(
        ("profile", "device", "label", "active"),
        [
            ("apple-metal", "auto", "Apple Metal · GGML", True),
            ("apple-metal", "cpu", "Apple Metal · GGML", False),
            ("vulkan", "auto", "CPU · GGML", False),  # CrispASR ships no Vulkan build
            ("cpu", "auto", "CPU · GGML", False),
        ],
    )
    def test_cohere_cards_show_the_runtime_crispasr_uses(
        self, host_env, settings, profile: str, device: str, label: str, active: bool
    ) -> None:
        controller = _make_controller(settings, FakeDownloads())
        controller._accelerator_status = SimpleNamespace(
            profile=profile, active=True, state="active", device_name="Radeon"
        )
        settings._settings.stt_device = device
        model = controller._catalog.by_id(BIG)
        assert model is not None
        assert controller._model_acceleration(model)[:2] == (label, active)

    def test_recommendation_follows_the_machine(self, host_env, settings, monkeypatch) -> None:
        monkeypatch.setattr(controller_mod, "system_ram_gb", lambda: 8.0)
        controller = _make_controller(settings, FakeDownloads())
        assert controller.recommendedCohereId == NANO

    def test_vocabulary_unsupported_names_languages_served_by_installed_cohere(
        self, host_env, settings
    ) -> None:
        controller = _make_controller(settings, FakeDownloads())
        assert controller.vocabularyUnsupported == []
        model = controller._catalog.by_id(NANO)
        assert model is not None
        settings.set_language_model("en", NANO)
        assert controller.vocabularyUnsupported == []  # assigned but not installed
        model_path(model, host_env).write_bytes(b"x")
        assert controller.vocabularyUnsupported == ["English"]
        settings.set_language_model("sv", NANO)  # Swedish is a favourite too
        assert controller.vocabularyUnsupported == ["Svenska", "English"]
        changed: list[bool] = []
        controller.rowsChanged.connect(lambda: changed.append(True))
        settings.set_language_model("sv", "")
        assert changed  # the property notifies through rowsChanged

    def test_featured_for_cohere(self, cohere_catalog) -> None:
        model = cohere_catalog.by_id(NANO)
        assert model is not None
        assert is_featured(model, ["sv", "en"], False, False)
        assert is_featured(model, ["ja"], False, False)
        assert not is_featured(model, ["sv", "ru"], False, False)
        assert is_featured(model, ["sv"], True, False)  # installed models always show

    def test_startup_fetches_a_missing_runtime_for_an_installed_model(
        self, host_env, settings
    ) -> None:
        catalog = load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")
        for cohere in (BIG, NANO):
            model = catalog.by_id(cohere)
            assert model is not None
            model_path(model, host_env).write_bytes(b"x")
        downloads = FakeDownloads()
        _make_controller(settings, downloads)
        # Once for the runtime, nothing for the models, nothing shown to the user.
        assert downloads.enqueued == ["crispasr-0.8.57-macos-arm64"] * 2  # enqueue dedups

    def test_startup_without_installed_cohere_enqueues_nothing(self, host_env, settings) -> None:
        downloads = FakeDownloads()
        _make_controller(settings, downloads)
        assert downloads.enqueued == []

    def test_removing_keeps_the_runtime_until_the_last_cohere_model_goes(
        self, host_env, settings
    ) -> None:
        catalog = load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")
        big, nano = catalog.by_id(BIG), catalog.by_id(NANO)
        assert big is not None and nano is not None
        for model in (big, nano):
            model_path(model, host_env).write_bytes(b"x")
        runtime = host_env / "runtimes" / "crispasr-0.8.57-macos-arm64"
        (runtime / "crispasr-macos-arm64").mkdir(parents=True)
        (runtime / "crispasr-macos-arm64" / "crispasr").write_text("x")
        sidecar = host_env / "runtimes" / "crispasr-0.8.57-macos-arm64.installed.json"
        sidecar.write_text('{"file_count": 1}')
        stale = host_env / "runtimes" / "crispasr-0.8.50-macos-arm64"
        stale.mkdir()
        downloads = FakeDownloads()
        controller = _make_controller(settings, downloads)
        controller.remove(BIG)
        assert not model_path(big, host_env).exists() and runtime.is_dir()
        controller.remove(NANO)
        assert not runtime.exists() and not stale.exists() and not sidecar.exists()

    def _install_runtime(self, host_env: Path) -> Path:
        runtime = host_env / "runtimes" / "crispasr-0.8.57-macos-arm64"
        (runtime / "crispasr-macos-arm64").mkdir(parents=True)
        (runtime / "crispasr-macos-arm64" / "crispasr").write_text("x")
        (host_env / "runtimes" / "crispasr-0.8.57-macos-arm64.installed.json").write_text(
            '{"file_count": 1}')
        return runtime

    def test_removing_a_model_unloads_its_engine_before_deleting_files(
        self, host_env, settings
    ) -> None:
        from viska.core.engines.manager import EngineManager, Priority

        catalog = load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")
        big, nano = catalog.by_id(BIG), catalog.by_id(NANO)
        assert big is not None and nano is not None
        for model in (big, nano):
            model_path(model, host_env).write_bytes(b"x")
        self._install_runtime(host_env)

        events: list[str] = []

        class Engine:
            def __init__(self, name: str, gguf: Path | None) -> None:
                self.name, self.gguf = name, gguf

            def unload(self) -> None:
                # Still on disk: the child is stopped before its files go away.
                still_there = self.gguf is None or self.gguf.exists()
                events.append(f"unload {self.name} files_present={still_there}")

        manager = EngineManager()
        for model in (big, nano):
            key = ("local", model.id, "0", "auto", str(host_env))
            manager.acquire_engine(
                key, lambda m=model: Engine(m.id, model_path(m, host_env)),
                priority=Priority.LOCAL,
            ).release()
        manager.acquire_engine(
            ("remote", "somewhere", nano.id), lambda: Engine("remote", None),
            priority=Priority.LOCAL,
        ).release()
        controller = ModelsController(settings, FakeDownloads(), engines=manager)
        controller.remove(BIG)
        assert events == [f"unload {BIG} files_present=True"]
        assert not model_path(big, host_env).exists()
        # The other model and the remote engine keep running.
        assert {info.key[1] for info in manager.loaded()} == {NANO, "somewhere"}
        controller.remove(NANO)
        assert events[1] == f"unload {NANO} files_present=True"
        manager.shutdown()

    def test_removing_the_last_model_unloads_before_the_runtime_goes(
        self, host_env, settings
    ) -> None:
        catalog = load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")
        nano = catalog.by_id(NANO)
        assert nano is not None
        model_path(nano, host_env).write_bytes(b"x")
        runtime = self._install_runtime(host_env)
        seen: list[tuple[list[bool], bool]] = []

        class Engines:
            def invalidate(self, predicate: Any) -> None:
                matches = [predicate(("local", m, "0", "auto", "/d")) for m in (BIG, NANO)]
                seen.append((matches, runtime.exists()))

        controller = ModelsController(settings, FakeDownloads(), engines=Engines())
        controller.remove(NANO)
        # Once for the model, once for every Cohere model before the runtime folder goes.
        assert seen[0] == ([False, True], True)
        assert seen[-1] == ([True, True], True)
        assert not runtime.exists()

    def test_a_runtime_stays_while_another_cohere_model_downloads(
        self, host_env, settings
    ) -> None:
        catalog = load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")
        big, nano = catalog.by_id(BIG), catalog.by_id(NANO)
        assert big is not None and nano is not None
        model_path(big, host_env).write_bytes(b"x")
        runtime = self._install_runtime(host_env)
        controller = _make_controller(settings, FakeDownloads())
        for active in ("queued", "preparing", "downloading", "verifying"):
            controller._on_state(NANO, active, "")
            model_path(big, host_env).write_bytes(b"x")
            controller.remove(BIG)
            assert runtime.is_dir(), active
        controller._on_state(NANO, "failed", "HTTP 500")  # no longer on its way
        model_path(big, host_env).write_bytes(b"x")
        controller.remove(BIG)
        assert not runtime.exists()

    def test_finished_download_assigns_cohere_once_model_and_runtime_are_installed(
        self, host_env, settings
    ) -> None:
        controller = _make_controller(settings, FakeDownloads())
        settings.set_language_model("en", "whisper-small-ggml-q5")
        model = controller._catalog.by_id(NANO)
        assert model is not None
        controller._on_finished(NANO)  # nothing installed yet
        assert settings.language_model_for("en") == "whisper-small-ggml-q5"
        model_path(model, host_env).write_bytes(b"x")
        controller._on_finished(NANO)  # weights only: the runtime is still missing
        assert settings.language_model_for("en") == "whisper-small-ggml-q5"
        runtime = host_env / "runtimes" / "crispasr-0.8.57-macos-arm64"
        (runtime / "crispasr-macos-arm64").mkdir(parents=True)
        (runtime / "crispasr-macos-arm64" / "crispasr").write_text("x")
        (host_env / "runtimes" / "crispasr-0.8.57-macos-arm64.installed.json").write_text(
            '{"file_count": 1}')
        controller._on_finished("crispasr-0.8.57-macos-arm64")  # a runtime id is no model row
        assert settings.language_model_for("en") == "whisper-small-ggml-q5"
        controller._on_finished(NANO)
        assert settings.language_model_for("en") == NANO

    def test_row_offers_download_while_the_runtime_is_missing(
        self, host_env, settings
    ) -> None:
        controller = _make_controller(settings, FakeDownloads())
        model = controller._catalog.by_id(NANO)
        assert model is not None
        model_path(model, host_env).write_bytes(b"x")
        row = next(r for r in controller.rows if r["id"] == NANO)
        assert row["installed"] is False and row["downloading"] is False
        assert row["featured"] is True  # the weights are on disk, so the row stays visible
        controller.download(NANO)
        assert controller._downloads.enqueued[-1] == NANO  # type: ignore[attr-defined]


# -- dictation ----------------------------------------------------------------------------


class TestDictation:
    @pytest.fixture
    def service(self, host_env, settings, monkeypatch):
        from viska.core.dictation import DictationService
        from viska.core.state import AppController

        catalog = load_catalog(user_path=NO_USER_CATALOG, platform="darwin-arm64")
        monkeypatch.setattr(dictation_mod, "load_catalog", lambda: catalog)
        monkeypatch.setattr(dictation_mod, "is_installed", lambda m, d: True)
        monkeypatch.setattr(registry_mod, "is_installed", lambda m, d: True)  # select_model
        svc = DictationService(AppController(), settings)
        yield svc, settings
        svc.shutdown()

    def test_cohere_is_never_used_for_auto_or_unsupported_languages(self, service) -> None:
        svc, settings = service
        settings.set_language_model("auto", BIG)  # a stale or hand-edited mapping
        settings.set_language_model("sv", BIG)
        settings.activeLanguage = "auto"
        model = svc.current_model()
        assert model is None or model.engine != "cohere"
        settings.activeLanguage = "sv"
        model = svc.current_model()
        assert model is not None and model.engine != "cohere"
        assert model.supports_language("sv")

    def test_cohere_is_used_for_a_supported_language(self, service) -> None:
        svc, settings = service
        settings.set_language_model("en", BIG)
        settings.activeLanguage = "en"
        model = svc.current_model()
        assert model is not None and model.id == BIG

    def test_edge_vad_covers_cohere_but_not_other_engines(self, service) -> None:
        svc, _settings = service
        dictation = type(svc)

        def job(engine: str) -> Any:
            return SimpleNamespace(is_live_recording=True, vad_enabled=True, engine_id="local",
                                   model=SimpleNamespace(engine=engine))

        for engine in ("cohere", "whispercpp", "fasterwhisper"):
            assert dictation._uses_edge_vad(job(engine))
        for engine in ("parakeet", "nemotron"):
            assert not dictation._uses_edge_vad(job(engine))

    def test_local_host_service_and_prompts_stay_whisper_only(self, service) -> None:
        svc, settings = service
        svc.local_host = SimpleNamespace()
        settings.useLocalHostService = True
        cohere = SimpleNamespace(engine="cohere")
        whisper = SimpleNamespace(engine="whispercpp")
        assert svc._loopback_allowed(cohere) is False
        assert svc._loopback_allowed(whisper) is True
        source = Path(dictation_mod.__file__).read_text(encoding="utf-8")
        assert source.count('"cohere"') == 1  # only the edge-VAD list names it
