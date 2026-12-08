"""The meeting picks its speech model by the meeting's language, not the dictation language."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_meeting import await_status, make_service

from viska.core import dictation as dictation_mod
from viska.core.models import registry
from viska.core.models.catalog import Catalog, CatalogModel, ModelLicense

LICENSE = ModelLicense(id="test", url="https://example.com/license")


def _model(model_id: str, engine: str, languages: tuple[str, ...], size: int,
           recommended: bool = False) -> CatalogModel:
    return CatalogModel(
        id=model_id, name=model_id, engine=engine, format="x", languages=languages,
        tier="x", recommended=recommended, url="https://example.com/m", sha256="0" * 64,
        size_bytes=size, license=LICENSE,
        runtime="crispasr" if engine == "cohere" else "",
    )


KB = _model("kb-whisper-small", "whispercpp", ("sv",), 175, recommended=True)
WHISPER = _model("whisper-small", "whispercpp", ("multi",), 190)
ENGLISH = _model("whisper-small-en", "whispercpp", ("en",), 190, recommended=True)
COHERE = _model("cohere", "cohere", ("en", "de", "fr"), 2300)
CATALOG = Catalog(models=(KB, WHISPER, ENGLISH, COHERE), problems=())


def _service(
    monkeypatch: Any, tmp_path: Path, installed: set[str], *, dictation_language: str = "sv",
    runtime_ready: bool = True, model_id: str = KB.id, mapped: dict[str, str] | None = None,
) -> Any:
    monkeypatch.setattr(dictation_mod, "load_catalog", lambda: CATALOG)
    in_place = lambda model, _directory: model.id in installed  # noqa: E731
    monkeypatch.setattr(dictation_mod, "is_installed", in_place)
    monkeypatch.setattr(registry, "is_installed", in_place)
    monkeypatch.setattr(dictation_mod, "runtime_ready_for",
                        lambda model, _directory: runtime_ready or model.engine != "cohere")
    settings = SimpleNamespace(
        models_dir_value=lambda: str(tmp_path),
        modelId=model_id,
        languageHint="",
        active_language_value=lambda: dictation_language,
        language_model_for=lambda code: (mapped or {}).get(code, ""),
    )
    service = SimpleNamespace(_settings=settings)
    service.current_model = lambda: dictation_mod.DictationService.current_model(service)
    service.model_for_language = lambda language: (
        dictation_mod.DictationService.model_for_language(service, language))
    return service


def test_meeting_language_beats_dictation_language_with_cohere(
    monkeypatch: Any, tmp_path: Path
) -> None:
    service = _service(monkeypatch, tmp_path, {KB.id, COHERE.id})
    assert service.current_model() is KB  # dictation: Swedish
    assert service.model_for_language("de") is COHERE


def test_without_cohere_a_multilingual_whisper_is_chosen_not_kb_whisper(
    monkeypatch: Any, tmp_path: Path
) -> None:
    service = _service(monkeypatch, tmp_path, {KB.id, WHISPER.id})
    assert service.model_for_language("de") is WHISPER


def test_dictation_language_model_is_not_used_for_another_language(
    monkeypatch: Any, tmp_path: Path
) -> None:
    service = _service(monkeypatch, tmp_path, {KB.id})
    assert service.model_for_language("de") is None
    assert service.model_for_language("sv") is KB


def test_auto_with_cohere_as_current_model_picks_multilingual_whisper(
    monkeypatch: Any, tmp_path: Path
) -> None:
    service = _service(monkeypatch, tmp_path, {COHERE.id, WHISPER.id, ENGLISH.id},
                       dictation_language="de", model_id=COHERE.id)
    assert service.current_model() is COHERE
    assert service.model_for_language("auto") is WHISPER
    assert service.model_for_language("") is WHISPER


def test_auto_with_cohere_only_has_no_model(monkeypatch: Any, tmp_path: Path) -> None:
    service = _service(monkeypatch, tmp_path, {COHERE.id, ENGLISH.id},
                       dictation_language="de", model_id=COHERE.id)
    assert service.model_for_language("auto") is None


def test_auto_prefers_a_multilingual_model_over_a_one_language_current_one(
    monkeypatch: Any, tmp_path: Path
) -> None:
    # KB-Whisper only knows Swedish: detecting the language needs the multilingual model.
    service = _service(monkeypatch, tmp_path, {KB.id, WHISPER.id})
    assert service.model_for_language("auto") is WHISPER


def test_auto_falls_back_to_the_current_whisper_model(monkeypatch: Any, tmp_path: Path) -> None:
    service = _service(monkeypatch, tmp_path, {KB.id})
    assert service.model_for_language("auto") is KB


def test_cohere_without_runtime_is_never_chosen(monkeypatch: Any, tmp_path: Path) -> None:
    service = _service(monkeypatch, tmp_path, {COHERE.id, WHISPER.id}, runtime_ready=False)
    assert service.model_for_language("de") is WHISPER
    only_cohere = _service(monkeypatch, tmp_path, {COHERE.id}, runtime_ready=False)
    assert only_cohere.model_for_language("de") is None


def test_mapped_cohere_without_runtime_is_skipped(monkeypatch: Any, tmp_path: Path) -> None:
    service = _service(monkeypatch, tmp_path, {COHERE.id, WHISPER.id}, runtime_ready=False,
                       mapped={"de": COHERE.id})
    assert service.model_for_language("de") is WHISPER


def test_mapped_model_wins_when_it_serves_the_language(
    monkeypatch: Any, tmp_path: Path
) -> None:
    service = _service(monkeypatch, tmp_path, {KB.id, COHERE.id, WHISPER.id},
                       mapped={"de": WHISPER.id})
    assert service.model_for_language("de") is WHISPER


@pytest.mark.parametrize("mapped", [{"de": KB.id}])
def test_mapped_model_that_does_not_support_the_language_is_ignored(
    monkeypatch: Any, tmp_path: Path, mapped: dict[str, str]
) -> None:
    service = _service(monkeypatch, tmp_path, {KB.id, WHISPER.id}, mapped=mapped)
    assert service.model_for_language("de") is WHISPER


def test_meeting_service_asks_for_the_model_of_the_meeting_language(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)
    asked: list[str] = []
    service._dictation.model_for_language = lambda language: asked.append(language)  # type: ignore[assignment]  # noqa: E501
    for chosen in ("de", ""):  # "" follows transcription_language(), "auto" in this fake
        assert service.start(str(path), 0, False, chosen)
        await_status(qtbot, service, "error")
        qtbot.waitUntil(lambda: not service.busy, timeout=5000)
    assert asked == ["de", "auto"]
    service.shutdown()
    manager.shutdown()
