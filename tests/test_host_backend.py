"""EngineManagerBackend on a real EngineManager: one shared engine instance."""

from __future__ import annotations

import asyncio
import threading
import time

import numpy as np
import pytest

from viska.core.engines import manager as manager_mod
from viska.core.engines.base import Segment, TranscribeResult
from viska.core.engines.manager import EngineManager, Priority
from viska.core.models.catalog import Catalog, CatalogModel, ModelLicense
from viska.core.models.registry import models_dir
from viska.core.settings import SettingsService
from viska.host.backend import EngineManagerBackend, HostUnavailable, ModelNotInstalled
from viska.host.models import HostGpuInfo

LICENSE = ModelLicense("MIT", "https://example.invalid")


def model(model_id: str, tier: str, languages: tuple[str, ...], engine="fasterwhisper"):
    return CatalogModel(
        id=model_id, name=model_id, engine=engine, format="ct2-fp16", languages=languages,
        tier=tier, recommended=False, url=f"https://example.invalid/{model_id}.bin",
        sha256="0" * 64, size_bytes=4, license=LICENSE,
    )


CATALOG = Catalog(
    models=(
        model("sv-large", "large", ("sv",)),
        model("sv-small", "small", ("sv",)),
        model("multi-large", "large", ("multi",)),
        model("en-medium", "medium", ("en",)),
        model("de-only", "medium", ("de",)),
    ),
    problems=(),
)


class FakeEngine:
    id = "fasterwhisper"

    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[tuple[int, str | None]] = []
        self.unloaded = False

    def unload(self) -> None:
        self.unloaded = True

    def transcribe(self, audio, language=None, on_segment=None):
        self.calls.append((audio.size, language))
        return TranscribeResult([Segment(f"hello from {self.name}", 0, 1000)], language)


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = SettingsService(tmp_path / "config.json")
    settings.vadEnabled = False  # no Silero model in unit tests
    made: dict[str, FakeEngine] = {}

    def create(model_, threads, device, directory):
        engine = FakeEngine(model_.id)
        made[model_.id] = engine
        return engine

    monkeypatch.setattr(manager_mod, "create_local_engine", create)
    engines = EngineManager()
    backend = EngineManagerBackend(
        engines, settings, gpu_info=HostGpuInfo("cuda", vram_mb=24000),
        catalog_loader=lambda: CATALOG,
    )

    def install(*ids: str) -> None:
        directory = models_dir(settings.models_dir_value())
        directory.mkdir(parents=True, exist_ok=True)
        for model_id in ids:
            (directory / f"{model_id}.bin").write_bytes(b"1234")

    yield settings, engines, backend, made, install
    backend.close()
    engines.shutdown()


def audio(seconds: float = 1.0) -> np.ndarray:
    return (np.sin(np.arange(int(16000 * seconds)) / 20) * 0.3).astype(np.float32)


def run(coro):
    return asyncio.run(coro)


def test_host_and_gui_share_one_engine_instance(env):
    settings, engines, backend, made, install = env
    install("sv-large")
    gui_model = CATALOG.by_id("sv-large")
    directory = models_dir(settings.models_dir_value())
    local = engines.acquire(
        gui_model, threads=settings.stt_threads_value(), device=settings.stt_device_value(),
        models_dir=directory, priority=Priority.LOCAL,
    )
    try:
        model_id = run(backend.resolve("sv", None))
        text = run(backend.transcribe(audio(), "sv", model_id))
        assert text == "hello from sv-large"
        assert len(made) == 1  # the REMOTE request did not load a second copy
        assert made["sv-large"] is local.engine
        assert made["sv-large"].calls == [(16000, "sv")]
        info = engines.loaded()
        assert len(info) == 1 and set(info[0].wanted_by) == {Priority.LOCAL, Priority.REMOTE}
    finally:
        local.release()


def test_remote_request_loads_when_gui_has_nothing_and_gui_reuses_it(env):
    settings, engines, backend, made, install = env
    install("sv-large")
    run(backend.transcribe(audio(), "sv", "sv-large"))
    lease = engines.acquire(
        CATALOG.by_id("sv-large"), threads=settings.stt_threads_value(),
        device=settings.stt_device_value(), models_dir=models_dir(settings.models_dir_value()),
        priority=Priority.LOCAL,
    )
    try:
        assert lease.engine is made["sv-large"] and len(made) == 1
    finally:
        lease.release()


def test_leases_are_released_after_a_request(env):
    _settings, engines, backend, _made, install = env
    install("sv-large")
    run(backend.transcribe(audio(), "sv", "sv-large"))
    assert [e.refs for e in engines.loaded()] == [0]


def test_local_dictation_goes_before_a_waiting_remote_request(env):
    settings, engines, backend, made, install = env
    install("sv-large")
    engine_started = threading.Event()
    release = threading.Event()
    order: list[str] = []
    original = FakeEngine.transcribe

    def slow(self, audio_, language=None, on_segment=None):
        order.append("start")
        engine_started.set()
        release.wait(5)
        return original(self, audio_, language, on_segment)

    FakeEngine.transcribe = slow  # type: ignore[method-assign]
    try:
        first = threading.Thread(
            target=backend.transcribe_blocking, args=(audio(), "sv", "sv-large")
        )
        first.start()
        assert engine_started.wait(5)
        lease = engines.acquire(
            CATALOG.by_id("sv-large"), threads=settings.stt_threads_value(),
            device=settings.stt_device_value(),
            models_dir=models_dir(settings.models_dir_value()), priority=Priority.LOCAL,
        )
        remote = threading.Thread(
            target=lambda: (backend.transcribe_blocking(audio(), "sv", "sv-large"),
                            order.append("remote"))
        )
        remote.start()
        time.sleep(0.3)  # the remote request is now queued behind the busy engine

        def local():
            lease.transcribe(audio(), "sv")
            order.append("local")

        local_thread = threading.Thread(target=local)
        local_thread.start()
        time.sleep(0.3)
        release.set()
        for t in (first, remote, local_thread):
            t.join(5)
        lease.release()
    finally:
        FakeEngine.transcribe = original  # type: ignore[method-assign]
    assert order.index("local") < order.index("remote")


# -- language to model ------------------------------------------------------------
def test_configured_model_wins_and_must_be_installed(env):
    settings, _engines, backend, _made, install = env
    install("sv-large", "sv-small")
    settings.set_host_model("sv", "sv-small")
    assert run(backend.resolve("sv", None)) == "sv-small"
    settings.set_host_model("sv", "en-medium")  # chosen but not installed
    with pytest.raises(ModelNotInstalled) as exc:
        run(backend.resolve("sv", None))
    assert exc.value.model_id == "en-medium"


def test_empty_mapping_uses_the_suggestion_but_only_installed(env):
    _settings, _engines, backend, _made, install = env
    install("sv-small")  # the ideal (sv-large) is not installed, a smaller one is
    assert run(backend.resolve("sv", None)) == "sv-small"
    with pytest.raises(ModelNotInstalled):
        run(backend.resolve("en", None))  # nothing usable for English


def test_auto_uses_the_sv_model_or_the_configured_auto_model(env):
    settings, _engines, backend, _made, install = env
    install("sv-large", "multi-large")
    assert run(backend.resolve(None, None)) == "sv-large"
    settings.set_host_model("auto", "multi-large")
    assert run(backend.resolve(None, None)) == "multi-large"


def test_other_languages_use_their_mapping_else_auto(env):
    settings, _engines, backend, _made, install = env
    install("sv-large", "de-only")
    assert run(backend.resolve("de", None)) == "sv-large"  # falls back to the auto model
    settings.set_host_model("de", "de-only")
    assert run(backend.resolve("de", None)) == "de-only"


def test_explicit_model_must_be_installed_catalog_whisper(env):
    _settings, _engines, backend, _made, install = env
    install("sv-large")
    assert run(backend.resolve("sv", "sv-large")) == "sv-large"
    for bad in ("sv-small", "does-not-exist"):
        with pytest.raises(ModelNotInstalled):
            run(backend.resolve("sv", bad))


def test_mapping_change_withdraws_remote_interest(env):
    settings, engines, backend, _made, install = env
    install("sv-large")
    run(backend.transcribe(audio(), "sv", "sv-large"))
    assert len(engines.loaded()) == 1
    settings.set_host_model("sv", "sv-small")
    assert engines.loaded() == []  # nobody else wanted it: unloaded


def test_mapping_change_keeps_engine_the_gui_still_wants(env):
    settings, engines, backend, made, install = env
    install("sv-large")
    engines.prewarm(
        CATALOG.by_id("sv-large"), threads=settings.stt_threads_value(),
        device=settings.stt_device_value(), models_dir=models_dir(settings.models_dir_value()),
        priority=Priority.LOCAL,
    ).done.wait(5)
    run(backend.transcribe(audio(), "sv", "sv-large"))
    settings.set_host_model("sv", "sv-small")
    assert len(engines.loaded()) == 1 and not made["sv-large"].unloaded


# -- introspection ----------------------------------------------------------------
def test_health_and_models_info(env):
    _settings, _engines, backend, _made, install = env
    assert run(backend.ready()) is False
    install("sv-large", "en-medium")
    assert run(backend.ready()) is True
    health = run(backend.health_info())
    assert health["model"] == "sv-large" and health["ready"] is True
    assert health["device"] == "cuda" and health["compute_type"] == "ct2-fp16"
    run(backend.transcribe(audio(), "sv", "sv-large"))
    info = run(backend.models_info())
    by_id = {m["id"]: m for m in info["models"]}
    assert set(by_id) == {"sv-large", "en-medium"}
    assert by_id["sv-large"]["loaded"] is True and by_id["en-medium"]["loaded"] is False
    assert info["loaded"] == ["sv-large"] and info["host_models"] == {}
    assert info["effective"]["sv"] == "sv-large" and info["effective"]["auto"] == "sv-large"


# -- pipeline details ---------------------------------------------------------------
def test_no_speech_audio_never_reaches_the_engine(env):
    settings, _engines, backend, made, install = env
    install("sv-large")
    settings.vadEnabled = True
    silent = np.zeros(16000, dtype=np.float32)
    assert run(backend.transcribe(silent, "sv", "sv-large")) == ""
    assert made == {}


def test_auto_language_is_passed_as_auto(env):
    _settings, _engines, backend, made, install = env
    install("sv-large")
    run(backend.transcribe(audio(), None, "sv-large"))
    assert made["sv-large"].calls == [(16000, "auto")]


def test_subtitle_hallucinations_are_dropped_at_the_edges(env, monkeypatch):
    settings, _engines, backend, _made, install = env
    install("sv-large")

    def transcribe(self, audio_, language=None, on_segment=None):
        return TranscribeResult(
            [Segment("Hej på dig", 0, 500), Segment("Tack för att du tittade", 500, 900)]
        )

    monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
    assert run(backend.transcribe(audio(), "sv", "sv-large")) == "Hej på dig"
    settings.filterSubtitlePhrases = False
    monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
    assert "Tack för att du tittade" in run(backend.transcribe(audio(), "sv", "sv-large"))


def test_load_failure_is_host_unavailable_without_details(env, monkeypatch):
    _settings, _engines, backend, _made, install = env
    install("sv-large")

    def broken(*_args):
        raise RuntimeError("/secret/path is broken")

    monkeypatch.setattr(manager_mod, "create_local_engine", broken)
    with pytest.raises(HostUnavailable) as exc:
        run(backend.transcribe(audio(), "sv", "sv-large"))
    assert "secret" not in str(exc.value)


def test_close_cancels_requests_waiting_for_a_busy_engine(env):
    _settings, engines, backend, _made, install = env
    install("sv-large")
    run(backend.transcribe(audio(), "sv", "sv-large"))  # loaded
    key = engines.loaded()[0].key
    lease = engines.acquire_engine(key, lambda: None, priority=Priority.LOCAL)  # type: ignore[arg-type,return-value]
    holder = threading.Event()
    errors: list[Exception] = []

    def hold() -> None:
        with lease.inference():
            holder.set()
            time.sleep(1.0)

    threading.Thread(target=hold).start()
    holder.wait(5)

    def request() -> None:
        try:
            backend.transcribe_blocking(audio(), "sv", "sv-large")
        except Exception as exc:
            errors.append(exc)

    waiter = threading.Thread(target=request)
    waiter.start()
    time.sleep(0.3)
    backend.close()
    waiter.join(3)
    lease.release()
    assert errors and isinstance(errors[0], HostUnavailable)
