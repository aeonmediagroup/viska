"""A failed runtime never takes over dictation; Download repairs a missing runtime."""

from __future__ import annotations

import hashlib
import io
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import viska.core.models.controller as controller_mod
import viska.core.runtimes as runtimes_mod
from viska.core.models.catalog import Catalog, CatalogModel, ModelLicense, load_catalog
from viska.core.models.controller import ModelsController
from viska.core.models.downloader import DownloadManager
from viska.core.models.registry import is_installed, model_path
from viska.core.runtimes import RuntimePin, runtime_installed
from viska.core.settings import SettingsService

WHISPER = "whisper-small-ggml-q5"
WEIGHTS = b"gguf-weights" * 50


def _tar_gz(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = type(self).routes.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def server():
    _Handler.routes = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", _Handler.routes
    httpd.shutdown()


@pytest.fixture
def world(qapp, qtbot, tmp_path: Path, server, monkeypatch: pytest.MonkeyPatch):
    base, routes = server
    archive = _tar_gz({"rt/crispasr": b"#!/bin/sh\n"})
    pin = RuntimePin(
        id="crispasr-test", runtime="crispasr", version="0.0.1", platform="darwin-arm64",
        requires=(), url=f"{base}/rt.tar.gz", sha256=hashlib.sha256(archive).hexdigest(),
        size_bytes=len(archive), executable="rt/crispasr", license=ModelLicense("MIT", ""),
    )
    model = CatalogModel(
        id="cohere-test", name="Cohere Test", engine="cohere", format="gguf-q8_0",
        languages=("en",), tier="small", recommended=False, url=f"{base}/model.gguf",
        sha256=hashlib.sha256(WEIGHTS).hexdigest(), size_bytes=len(WEIGHTS),
        license=ModelLicense("Apache-2.0", ""), runtime="crispasr", platforms=("darwin-arm64",),
    )
    routes["/model.gguf"] = WEIGHTS
    monkeypatch.setattr(runtimes_mod, "load_runtime_pins", lambda path=None: (pin,))
    monkeypatch.setattr(runtimes_mod, "current_platform", lambda: "darwin-arm64")
    monkeypatch.setattr(runtimes_mod, "cpu_flags", lambda: frozenset())
    monkeypatch.setattr(controller_mod, "models_dir", lambda override="": tmp_path)
    whisper_models = load_catalog(platform="darwin-arm64").models
    monkeypatch.setattr(
        controller_mod, "load_catalog",
        lambda *a, **k: Catalog(models=(model, *whisper_models), problems=()),
    )
    settings = SettingsService(tmp_path / "config.json")
    settings.setLanguageFavorite("en", True)
    settings.set_language_model("en", WHISPER)
    manager = DownloadManager(tmp_path)
    controller = ModelsController(settings, manager)
    queued: list[str] = []
    manager.stateChanged.connect(
        lambda mid, state, _d: queued.append(mid) if state == "queued" else None)
    yield SimpleWorld(controller, manager, settings, pin, model, routes, archive, queued,
                      tmp_path, qtbot)
    manager.shutdown()


class SimpleWorld:
    def __init__(self, controller, manager, settings, pin, model, routes, archive, queued,
                 directory, qtbot) -> None:
        self.controller, self.manager, self.settings = controller, manager, settings
        self.pin, self.model, self.routes, self.archive = pin, model, routes, archive
        self.queued, self.dir, self.qtbot = queued, directory, qtbot

    def row(self) -> dict[str, Any]:
        return next(r for r in self.controller.rows if r["id"] == self.model.id)

    def wait_idle(self) -> None:
        self.qtbot.waitUntil(lambda: self.manager.pending == (), timeout=15000)
        self.qtbot.wait(100)  # let the queued signals reach the controller


class TestRuntimeFailure:
    def test_failed_runtime_keeps_whisper_and_the_row_offers_download(self, world) -> None:
        # No archive route: the runtime download fails with HTTP 404, the model succeeds.
        world.controller.download(world.model.id)
        world.wait_idle()
        assert is_installed(world.model, world.dir)
        assert not runtime_installed(world.pin, world.dir)
        assert world.settings.language_model_for("en") == WHISPER
        row = world.row()
        assert row["installed"] is False and row["downloading"] is False
        assert row["failed"] is True and "HTTP 404" in row["state"]
        assert row["featured"] is True

    def test_download_then_fetches_only_the_runtime_and_assigns(self, world) -> None:
        world.controller.download(world.model.id)
        world.wait_idle()
        assert world.settings.language_model_for("en") == WHISPER
        world.queued.clear()
        world.routes["/rt.tar.gz"] = world.archive  # the network is back
        world.controller.download(world.model.id)
        world.wait_idle()
        assert world.queued == [world.pin.id]  # the weights are not fetched again
        assert runtime_installed(world.pin, world.dir)
        row = world.row()
        assert row["installed"] is True and row["failed"] is False
        assert row["downloading"] is False
        assert world.settings.language_model_for("en") == world.model.id

    def test_runtime_error_reaches_a_model_that_is_already_installed(self, world) -> None:
        model_path(world.model, world.dir).write_bytes(WEIGHTS)
        assert is_installed(world.model, world.dir)
        failures: list[tuple[str, str]] = []
        world.manager.downloadFailed.connect(lambda mid, err: failures.append((mid, err)))
        world.controller.download(world.model.id)
        world.wait_idle()
        assert world.queued == [world.pin.id]
        assert [mid for mid, _ in failures] == [world.pin.id, world.model.id]
        row = world.row()
        assert row["failed"] is True and row["downloading"] is False
        assert row["installed"] is False
        assert world.settings.language_model_for("en") == WHISPER


class TestOnboardingRuntimeFailure:
    @pytest.fixture
    def wizard(self, world, monkeypatch: pytest.MonkeyPatch):
        import viska.core.onboarding as onboarding_mod

        monkeypatch.setattr(onboarding_mod, "recommend_model", lambda *a, **kw: world.model)
        monkeypatch.setattr(onboarding_mod, "models_dir", lambda override="": world.dir)
        return onboarding_mod.OnboardingController(
            world.settings, downloads=world.manager, ui_language="en"
        )

    def test_a_failed_runtime_fails_the_step_and_try_again_fetches_it(
        self, world, wizard
    ) -> None:
        states: list[str] = []
        wizard.stateChanged.connect(states.append)
        wizard.startDownload()
        world.wait_idle()
        # The weights arrived, the runtime did not: no "done", nothing assigned.
        assert is_installed(world.model, world.dir)
        assert states[-1] == "failed" and "HTTP 404" in wizard.errorDetail
        assert wizard.modelInstalled is False
        assert world.settings.language_model_for("en") == WHISPER

        world.routes["/rt.tar.gz"] = world.archive
        world.queued.clear()
        wizard.startDownload()
        world.wait_idle()
        assert world.queued == [world.pin.id]
        assert states[-1] == "done" and wizard.modelInstalled is True
        assert world.settings.language_model_for("en") == world.model.id
