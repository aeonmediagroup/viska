"""Multilingual favorites and deferred switching for 0.5.70."""

from viska.core.languages import LanguageController
from viska.core.models.catalog import Catalog, CatalogModel, ModelLicense, load_catalog
from viska.core.settings import ACTIVE_LANGUAGES, SettingsService
from viska.core.state import AppController


def _multilingual() -> CatalogModel:
    return CatalogModel(
        id="multi", name="Multilingual", engine="fasterwhisper", format="ct2",
        languages=("multi",), tier="small", recommended=True,
        url="https://example.org/model.bin", sha256="a" * 64, size_bytes=1,
        license=ModelLicense("MIT", "https://example.org"),
    )


def test_one_multilingual_model_enables_every_dictation_language(
    qapp, tmp_path, monkeypatch
) -> None:
    import viska.core.languages as module

    model = _multilingual()
    monkeypatch.setattr(module, "load_catalog", lambda: Catalog((model,), ()))
    monkeypatch.setattr(module, "installed_models", lambda _catalog, _directory: (model,))
    settings = SettingsService(tmp_path / "settings.json")
    for code in ACTIVE_LANGUAGES:
        settings.setLanguageFavorite(code, True)
    controller = LanguageController(settings, AppController())
    assert controller.available_codes() == settings.language_favorites_value()
    assert set(controller.available_codes()) == set(ACTIVE_LANGUAGES)


def test_cycle_skips_missing_models_and_defers_during_recording(
    qapp, tmp_path, monkeypatch
) -> None:
    import viska.core.languages as module

    model = _multilingual()
    monkeypatch.setattr(module, "load_catalog", lambda: Catalog((model,), ()))
    installed = [model]
    monkeypatch.setattr(module, "installed_models", lambda _catalog, _directory: tuple(installed))
    settings = SettingsService(tmp_path / "settings.json")
    settings.setLanguageFavorite("fr", True)
    state = AppController()
    controller = LanguageController(settings, state)
    assert controller.available_codes() == ["sv", "en", "fr"]
    state.startListening()
    controller.cycle()
    assert settings.active_language_value() == "sv"
    assert controller.next_code() == "fr"
    state.startTranscribing()
    assert settings.active_language_value() == "sv"
    state.reset()
    assert settings.active_language_value() == "en"
    installed.clear()
    assert controller.available_codes() == []
    controller.cycle()
    assert settings.active_language_value() == "en"


def test_pinned_english_and_multilingual_ct2_catalog_entries(tmp_path) -> None:
    catalog = load_catalog(user_path=tmp_path / "missing.json")
    for model_id, expected_language in (
        ("whisper-small-en-ct2", "en"),
        ("whisper-medium-en-ct2", "en"),
        ("whisper-small-ct2", "multi"),
        ("whisper-medium-ct2", "multi"),
    ):
        model = catalog.by_id(model_id)
        assert model is not None
        assert model.engine == "fasterwhisper"
        assert expected_language in model.languages
        assert {file.name for file in model.files} == {
            "model.bin", "config.json", "tokenizer.json", "vocabulary.txt"
        }
        assert all(file.size_bytes > 0 and len(file.sha256) == 64 for file in model.files)


def test_legacy_explicit_language_is_migrated_without_losing_model(tmp_path) -> None:
    import json

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "schema_version": 10,
        "active_language": "sv",
        "language_hint": "de",
        "language_models": {"de": "saved-model"},
    }))
    settings = SettingsService(path)
    assert settings.active_language_value() == "de"
    assert settings.languageHint == "auto"
    assert settings.language_model_for("de") == "saved-model"


def test_every_catalog_language_can_be_chosen() -> None:
    """A model's languages are only useful if dictation and meetings can select them."""
    from viska.core.languages import LANGUAGE_NAMES

    catalog_codes = {
        code for model in load_catalog().models for code in model.languages if code != "multi"
    }
    assert catalog_codes <= set(ACTIVE_LANGUAGES)
    assert set(ACTIVE_LANGUAGES) <= set(LANGUAGE_NAMES)
