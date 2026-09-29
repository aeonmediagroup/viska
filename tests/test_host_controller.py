"""HostController: settings-driven lifecycle and status for the UI (B3a)."""

from __future__ import annotations

import pytest

from viska.core.engines.manager import EngineManager
from viska.core.settings import SettingsService
from viska.host.controller import HostController
from viska.host.server import HostStats, HostTokenUnavailable


class FakeServer:
    instances: list[FakeServer] = []

    def __init__(self, engines, settings, fail: Exception | None = None) -> None:
        self.settings = settings
        self.fail = fail
        self.running = False
        self.stats = HostStats()
        self.starts = 0
        FakeServer.instances.append(self)

    @property
    def port(self) -> int:
        return self.settings.host_port_value()

    @property
    def is_running(self) -> bool:
        return self.running

    def start(self) -> None:
        if self.fail is not None:
            raise self.fail
        self.starts += 1
        self.running = True

    def stop(self) -> None:
        self.running = False


@pytest.fixture
def env(qapp, tmp_path):
    FakeServer.instances = []
    settings = SettingsService(tmp_path / "config.json")
    engines = EngineManager()
    yield settings, engines
    engines.shutdown()


def controller(env, fail=None):
    settings, engines = env
    return HostController(
        settings, engines, server_factory=lambda e, s: FakeServer(e, s, fail)
    )


def test_off_by_default_nothing_starts(env):
    c = controller(env)
    c.apply()
    assert c.running is False and c.url == "" and c.lastError == ""
    assert FakeServer.instances == []


def test_follows_the_enabled_setting(env, qtbot):
    settings, _ = env
    c = controller(env)
    with qtbot.waitSignal(c.runningChanged):
        settings.hostEnabled = True
    assert c.running and c.url == "http://127.0.0.1:8765"
    assert FakeServer.instances[0].running
    with qtbot.waitSignal(c.runningChanged):
        settings.hostEnabled = False
    assert not c.running and c.url == "" and not FakeServer.instances[0].running


def test_apply_starts_when_already_enabled(env):
    settings, _ = env
    settings.hostEnabled = True
    c = controller(env)
    c.apply()
    assert c.running


def test_port_change_restarts_a_running_server(env):
    settings, _ = env
    c = controller(env)
    settings.hostEnabled = True
    settings.hostPort = 9100
    assert c.running and c.url == "http://127.0.0.1:9100"
    assert len(FakeServer.instances) == 2 and not FakeServer.instances[0].running


def test_port_change_while_stopped_does_nothing(env):
    settings, _ = env
    c = controller(env)
    settings.hostPort = 9100
    assert not c.running and FakeServer.instances == []


def test_busy_port_is_surfaced_not_raised(env, qtbot):
    settings, _ = env
    c = controller(env, fail=OSError(98, "Address already in use"))
    with qtbot.waitSignal(c.lastErrorChanged):
        settings.hostEnabled = True
    assert not c.running
    assert "8765" in c.lastError and "already in use" in c.lastError
    settings.hostEnabled = False  # switching it off clears the message
    assert c.lastError == ""


def test_missing_token_is_surfaced(env):
    settings, _ = env
    c = controller(env, fail=HostTokenUnavailable("no token"))
    settings.hostEnabled = True
    assert not c.running and "VISKA_HOST_TOKEN" in c.lastError


def test_unexpected_failure_is_surfaced(env):
    settings, _ = env
    c = controller(env, fail=RuntimeError("boom"))
    settings.hostEnabled = True
    assert not c.running and c.lastError != ""


def test_missing_extra_is_surfaced(env, monkeypatch):
    import builtins

    settings, _ = env
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "viska.host.server":
            raise ImportError("No module named 'starlette'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    c = controller(env)
    settings.hostEnabled = True
    assert not c.running and "viska[host]" in c.lastError


def test_refresh_reports_loaded_models_and_counters(env, qtbot):
    from viska.core.engines.manager import Priority

    settings, engines = env
    c = controller(env)
    settings.hostEnabled = True
    lease = engines.acquire_engine(
        ("local", "kb-whisper-large-ct2", "0", "auto", "/m"),
        lambda: type("E", (), {"unload": lambda self: None})(),
        priority=Priority.REMOTE,
    )
    FakeServer.instances[0].stats.record(True)
    FakeServer.instances[0].stats.record(False)
    with qtbot.waitSignal(c.requestsChanged):
        c.refresh()
    assert c.loadedModels == ["kb-whisper-large-ct2"]
    assert (c.requests, c.errors) == (2, 1)
    lease.release()
    settings.hostEnabled = False
    assert c.loadedModels == []


def test_crashed_server_thread_is_reported(env):
    settings, _ = env
    c = controller(env)
    settings.hostEnabled = True
    FakeServer.instances[0].running = False  # died on its own
    c.refresh()
    assert not c.running and "stopped unexpectedly" in c.lastError


def test_shutdown_stops_and_ignores_later_changes(env):
    settings, _ = env
    c = controller(env)
    settings.hostEnabled = True
    c.shutdown()
    assert not c.running and not FakeServer.instances[0].running
    settings.hostEnabled = True
    assert len(FakeServer.instances) == 1
