"""HostController: settings-driven lifecycle and status for the UI (B3a)."""

from __future__ import annotations

import logging

import pytest

from viska.core import secrets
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

    def rotate_token(self):
        return secrets.rotate_host_token()


@pytest.fixture
def env(qapp, tmp_path):
    FakeServer.instances = []
    settings = SettingsService(tmp_path / "config.json")
    engines = EngineManager()
    yield settings, engines
    engines.shutdown()


def controller(env, fail=None, probe=None, clipboard=None, owner=None):
    settings, engines = env
    return HostController(
        settings,
        engines,
        server_factory=lambda e, s: FakeServer(e, s, fail),
        service_probe=probe or (lambda port: None),  # never touch a real local service
        clipboard=clipboard,
        port_owner_probe=owner or (lambda port: "other"),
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
    assert "8765" in c.lastError and "used by another program" in c.lastError
    assert c.lastErrorCommand == ""
    settings.hostEnabled = False  # switching it off clears the message
    assert c.lastError == ""


def test_busy_port_of_the_old_standalone_server_names_it_and_offers_the_stop_command(
    env, qtbot
):
    settings, _ = env
    copied: list[str] = []
    c = controller(
        env,
        fail=OSError(98, "Address already in use"),
        owner=lambda port: "legacy_remote",
        clipboard=lambda text: copied.append(text) or True,
    )
    with qtbot.waitSignal(c.lastErrorChanged):
        settings.hostEnabled = True
    assert "Port 8765 is used by the old standalone Viska Remote server" in c.lastError
    assert c.lastErrorCommand == "sudo systemctl disable --now viska-remote"
    assert c.copyErrorCommand() is True
    assert copied == ["sudo systemctl disable --now viska-remote"]
    settings.hostEnabled = False
    assert c.lastError == "" and c.lastErrorCommand == ""
    assert c.copyErrorCommand() is False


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


# -- background service: no second server on the port (B5) ------------------------------


def test_running_service_is_detected_and_no_second_server_starts(env):
    settings, _ = env
    c = controller(env, probe=lambda port: {"status": "ok"})
    settings.hostEnabled = True
    assert c.externalService and not c.running
    assert FakeServer.instances == []
    settings.hostEnabled = False
    assert not c.externalService


def test_service_going_away_hands_the_port_to_the_app(env):
    settings, _ = env
    answers = [{"status": "ok"}, {"status": "ok"}, None, None]  # start, refresh x2, restart
    c = controller(env, probe=lambda port: answers.pop(0))
    settings.hostEnabled = True
    assert c.externalService
    c.refresh()  # still there
    assert c.externalService and FakeServer.instances == []
    c.refresh()  # gone: the in-app switch is still on, so serve in the app
    assert not c.externalService and c.running


def test_probe_uses_the_configured_port(env):
    settings, _ = env
    seen: list[int] = []
    settings.hostPort = 9100
    c = controller(env, probe=lambda port: seen.append(port))
    settings.hostEnabled = True
    assert seen == [9100] and c.running


# -- token and pairing: the secret only leaves through explicit slots (B5) -----------------

SECRET_ENV = "VISKA_HOST_TOKEN"


@pytest.fixture
def keyring_token(monkeypatch):
    """An in-memory host token store instead of the (null) keyring."""
    store: dict[str, str] = {}
    monkeypatch.delenv(SECRET_ENV, raising=False)
    monkeypatch.setattr(secrets, "get_key", lambda account: store.get(account))
    monkeypatch.setattr(secrets, "get_key_guarded", lambda account: store.get(account))
    monkeypatch.setattr(
        secrets, "set_key", lambda account, value: store.__setitem__(account, value) or True
    )
    return store


def test_reveal_and_copy_return_the_token_without_logging_it(env, keyring_token, caplog):
    copied: list[str] = []
    c = controller(env, clipboard=lambda text: copied.append(text) or True)
    with caplog.at_level(logging.DEBUG):
        token = c.revealToken()
        assert token and c.revealToken() == token  # created once, then stable
        assert c.copyToken() is True
    assert copied == [token]
    assert token not in caplog.text
    assert keyring_token[secrets.HOST_TOKEN_ACCOUNT] == token


def test_rotate_replaces_the_token_and_never_logs_either_value(env, keyring_token, caplog):
    c = controller(env)
    old = c.revealToken()
    changed: list[bool] = []
    c.tokenChanged.connect(lambda: changed.append(True))
    with caplog.at_level(logging.DEBUG):
        assert c.rotateToken() is True
    new = c.revealToken()
    assert new and new != old and changed == [True]
    assert old not in caplog.text and new not in caplog.text
    assert "host_token_rotated" in caplog.text


def test_rotate_restarts_installed_linux_service(env, keyring_token, monkeypatch):
    from pathlib import Path

    import viska.host.controller as host_controller
    from viska.host import service

    commands: list[list[str]] = []
    monkeypatch.setattr(host_controller.sys, "platform", "linux")
    monkeypatch.setattr(service, "_unit_path", lambda: Path(__file__))
    monkeypatch.setattr(service, "write_host_env", lambda token: None)
    monkeypatch.setattr(service, "_checked", lambda command: commands.append(command))
    assert controller(env).rotateToken()
    assert commands == [["systemctl", "--user", "try-restart", service.SYSTEMD_UNIT]]


def test_rotate_goes_through_the_running_server(env, keyring_token):
    settings, _ = env
    c = controller(env)
    settings.hostEnabled = True
    rotated: list[str | None] = []
    server = FakeServer.instances[0]
    server.rotate_token = lambda: rotated.append(secrets.rotate_host_token()) or rotated[-1]
    assert c.rotateToken() is True
    assert rotated and rotated[0] == c.revealToken()


def test_rotate_is_refused_when_the_environment_overrides_the_token(env, monkeypatch):
    monkeypatch.setenv(SECRET_ENV, "from-env")
    c = controller(env)
    assert c.tokenFromEnvironment is True
    assert c.rotateToken() is False
    assert c.revealToken() == "from-env"


def test_rotate_fails_cleanly_without_a_keyring(env, monkeypatch):
    monkeypatch.delenv(SECRET_ENV, raising=False)
    monkeypatch.setattr(secrets, "rotate_host_token", lambda: None)
    assert controller(env).rotateToken() is False


def test_pairing_link_and_qr_carry_the_token_but_are_never_logged(env, keyring_token, caplog):
    copied: list[str] = []
    c = controller(env, clipboard=lambda text: copied.append(text) or True)
    url = "https://my-pc.tail1234.ts.net:8765"
    with caplog.at_level(logging.DEBUG):
        link = c.pairingLink(url)
        assert c.copyPairingLink(url) is True
        qr = c.pairingQr(url)
    token = c.revealToken()
    assert link.startswith("viska-voice://pair?url=https%3A%2F%2F") and f"token={token}" in link
    assert copied == [link]
    assert qr == "" or qr.startswith("data:image/png;base64,")
    assert token not in caplog.text
    assert c.pairingLink("") == ""  # nothing to pair with before publishing


def test_loaded_models_info_has_names_and_idle_buckets(env, qtbot):
    from viska.core.engines.manager import Priority

    settings, engines = env
    c = controller(env)
    settings.hostEnabled = True
    lease = engines.acquire_engine(
        ("local", "kb-whisper-large-ct2", "0", "auto", "/m"),
        lambda: type("E", (), {"unload": lambda self: None})(),
        priority=Priority.REMOTE,
    )
    lease.release()
    c.refresh()
    info = c.loadedModelsInfo
    assert len(info) == 1
    assert info[0]["model"] == "kb-whisper-large-ct2" and "Whisper" in info[0]["name"]
    assert info[0]["idleSeconds"] % 10 == 0 and info[0]["busy"] is False
