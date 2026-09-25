"""Model list relevance: which models the default Models view shows, and in what order."""

from __future__ import annotations

from viska.core.models.catalog import load_catalog
from viska.core.models.controller import display_name, group_order, is_featured


def _model(model_id: str):
    model = load_catalog().by_id(model_id)
    assert model is not None
    return model


def test_display_names_drop_language_and_engine_suffixes() -> None:
    assert display_name(_model("kb-whisper-small-ct2")) == "KB-Whisper Small"
    assert display_name(_model("whisper-large-v3-ggml-q5")) == "Whisper Large v3"
    assert display_name(_model("whisper-small-en-ggml-q5")) == "Whisper Small EN"


def test_group_order_follows_favourite_languages() -> None:
    assert group_order(["sv", "en"]) == {"sv": 0, "en": 1, "multi": 2}
    assert group_order(["en"]) == {"en": 0, "multi": 1, "sv": 2}
    assert group_order(["de"]) == {"multi": 0, "sv": 1, "en": 2}


def test_swedish_only_user_does_not_see_english_specialists() -> None:
    favorites = ["sv"]
    assert is_featured(_model("kb-whisper-small-ggml-q5"), favorites, False, False)
    assert not is_featured(_model("whisper-small-en-ggml-q5"), favorites, False, False)
    assert is_featured(_model("whisper-large-v3-turbo-ggml-q5"), favorites, False, False)
    assert not is_featured(_model("whisper-medium-ggml-q5"), favorites, False, False)


def test_installed_models_are_always_featured() -> None:
    assert is_featured(_model("whisper-small-en-ggml-q5"), ["sv"], True, False)


def test_ct2_models_need_nvidia_and_a_relevant_language() -> None:
    model = _model("kb-whisper-small-ct2")
    assert not is_featured(model, ["sv"], False, False)
    assert is_featured(model, ["sv"], False, True)
    assert not is_featured(model, ["en"], False, True)


def test_other_languages_surface_large_multilingual_models() -> None:
    assert is_featured(_model("whisper-large-v3-ggml-q5"), ["sv", "de"], False, False)
    assert not is_featured(_model("whisper-large-v3-ggml-q5"), ["sv", "en"], False, False)


def test_rows_keep_each_group_contiguous(qapp, tmp_path) -> None:
    from viska.core.models.controller import ModelsController
    from viska.core.models.downloader import DownloadManager
    from viska.core.settings import SettingsService

    settings = SettingsService(tmp_path / "config.json")
    controller = ModelsController(settings, DownloadManager(tmp_path / "models"))

    groups = [row["group"] for row in controller.rows]
    seen: list[str] = []
    for group in groups:
        if not seen or seen[-1] != group:
            assert group not in seen, groups
            seen.append(group)
    assert all(row["displayName"] and row["speedLabel"] for row in controller.rows
               if row["downloadable"])
