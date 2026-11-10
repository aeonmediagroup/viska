"""Regression tests for stuck Secret Service reads and host watchdogs."""

from __future__ import annotations

import asyncio
import socket
import stat
import threading
import time

import keyring
from starlette.testclient import TestClient
from test_host_server import FakeBackend, FakeProofreader, HostSettings

from viska.core import keyring_guard, secrets
from viska.host import notify, service
from viska.host.server import create_app


class HungKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        self.block = threading.Event()
        self.calls = 0

    def get_password(self, service: str, username: str) -> str | None:
        self.calls += 1
        self.block.wait()
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        raise RuntimeError("not available")

    def delete_password(self, service: str, username: str) -> None:
        raise RuntimeError("not available")


def test_stuck_keyring_is_single_flight_and_health_dictation_still_work(monkeypatch) -> None:
    fake = HungKeyring()
    monkeypatch.setattr(keyring_guard.keyring, "get_keyring", lambda: fake)
    account = "hung-test"
    keyring_guard.invalidate(account)
    before = threading.active_count()
    started = time.monotonic()
    assert keyring_guard.guarded_get_key(account, deadline=0.02) is None
    assert time.monotonic() - started < 0.3
    assert keyring_guard.last_failure_reason(account) == "keyring_timeout"
    backend = FakeBackend()
    with TestClient(create_app(backend, lambda: HostSettings(), lambda: "test-token",
                               FakeProofreader())) as client:
        for _ in range(100):
            started = time.monotonic()
            assert client.get("/health").status_code == 200
            assert time.monotonic() - started < 1
        assert keyring_guard.guarded_get_key(account, deadline=0.01) is None
        assert fake.calls == 1
        assert asyncio.run(backend.transcribe(
            __import__("numpy").zeros(16000, dtype="float32"), "sv", "test"))
    fake.block.set()
    time.sleep(0.05)
    assert threading.active_count() <= before + 2


def test_locked_collection_does_not_unlock(monkeypatch) -> None:
    time.sleep(0.05)
    monkeypatch.setattr(keyring_guard, "_read", lambda _account: (None, "keyring_locked"))
    keyring_guard.invalidate("locked-test")
    assert keyring_guard.guarded_get_key("locked-test") is None
    assert keyring_guard.last_failure_reason("locked-test") == "keyring_locked"


def test_sd_notify_datagram(tmp_path, monkeypatch) -> None:
    import os

    address = str(tmp_path / "s")
    if len(address.encode()) > 100:
        address = str(tmp_path.parent.parent / f"n-{os.getpid()}")
    actual = address
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
        receiver.bind(actual)
        receiver.settimeout(1)
        monkeypatch.setenv("NOTIFY_SOCKET", address)
        notify.sd_notify("READY=1")
        notify.sd_notify("WATCHDOG=1")
        assert receiver.recv(64) == b"READY=1"
        assert receiver.recv(64) == b"WATCHDOG=1"


def test_host_env_is_token_only_and_private(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(service.platformdirs, "user_config_dir", lambda _name: str(tmp_path))
    path = service.write_host_env("safe-test-token")
    assert path.read_text() == f"{secrets.HOST_TOKEN_ENV}=safe-test-token\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    unit = service.render_systemd_unit(["viska", "--host"])
    for directive in ("Type=notify", "NotifyAccess=main", "WatchdogSec=60",
                      "Restart=always", "EnvironmentFile=-%h/.config/viska/host.env"):
        assert directive in unit


def test_reload_updates_idle_setting(tmp_path) -> None:
    from viska.core.settings import SettingsService

    path = tmp_path / "config.json"
    settings = SettingsService(path)
    path.write_text('{"engine_idle_unload_minutes": 3}')
    settings.reload_from_disk()
    assert settings.engine_idle_unload_minutes_value() == 3


def test_chunked_body_larger_than_limit_is_rejected(monkeypatch) -> None:
    import viska.host.server as host_server

    monkeypatch.setattr(host_server, "MAX_UPLOAD_BYTES", 20)
    with TestClient(create_app(FakeBackend(), lambda: HostSettings(),
                               lambda: "test-token", FakeProofreader())) as client:
        result = client.post("/v1/audio/transcriptions", headers={
            "Authorization": "Bearer test-token", "Content-Type": "multipart/form-data; boundary=a",
        }, content=iter([b"--a\r\n", b"x" * 21, b"\r\n--a--\r\n"]))
    assert result.status_code == 413 and result.json() == {"error": "too_long"}


def test_keyring_read_waits_its_turn_instead_of_reporting_a_missing_key(monkeypatch) -> None:
    """A read behind a healthy one gets the stored key, not None (0.7.8)."""
    release = threading.Event()

    def read(account: str) -> tuple[str | None, str | None]:
        if account == "slow-first":
            release.wait(1)
        return f"value-{account}", None

    monkeypatch.setattr(keyring_guard, "_read", read)
    for account in ("slow-first", "second"):
        keyring_guard.invalidate(account)
    first = threading.Thread(target=keyring_guard.guarded_get_key, args=("slow-first",))
    first.start()
    time.sleep(0.02)
    threading.Timer(0.05, release.set).start()
    assert keyring_guard.guarded_get_key("second", deadline=1.0) == "value-second"
    first.join(1)


def test_nobody_waits_behind_a_stuck_keyring_read(monkeypatch) -> None:
    block = threading.Event()

    def read(account: str) -> tuple[str | None, str | None]:
        block.wait(5)
        return None, None

    monkeypatch.setattr(keyring_guard, "_read", read)
    for account in ("stuck", "other"):
        keyring_guard.invalidate(account)
    assert keyring_guard.guarded_get_key("stuck", deadline=0.05) is None
    started = time.monotonic()
    assert keyring_guard.guarded_get_key("other", deadline=1.0) is None
    assert time.monotonic() - started < 0.2
    assert keyring_guard.last_failure_reason("other") == "keyring_timeout"
    block.set()
    time.sleep(0.05)
