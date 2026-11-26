"""The local-network listener of HostServer under real uvicorn with real TLS."""

from __future__ import annotations

import asyncio
import socket
import ssl

import httpx
import pytest
import websocket

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")
pytest.importorskip("cryptography")

from viska.core.engines.manager import EngineManager  # noqa: E402
from viska.core.hostclient import host_http_client, host_ws_connect  # noqa: E402
from viska.core.settings import SettingsService  # noqa: E402
from viska.host import lan, tls  # noqa: E402
from viska.host import server as server_mod  # noqa: E402
from viska.host.server import HostServer, HostSettings, create_app  # noqa: E402

TOKEN = "lan-test-token-0123456789abcdef"


class QuietProofreader:
    available = False

    async def proofread(self, text, language, timeout, system_override=""):  # pragma: no cover
        return text


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def env(qapp, tmp_path, monkeypatch):
    # Bind the "LAN" listener to loopback in tests: no firewall prompts, same code path.
    monkeypatch.setattr(server_mod, "LAN_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("VISKA_HOST_TOKEN", TOKEN)
    settings = SettingsService(tmp_path / "config.json")
    engines = EngineManager()
    tls_dir = tmp_path / "host-tls"
    servers: list[HostServer] = []

    def make(lan_enabled: bool = False, port: int | None = None) -> HostServer:
        if lan_enabled:
            settings.hostLanEnabled = True
        settings.hostLanPort = port or free_port()
        server = HostServer(engines, settings, port=0, proofreader=QuietProofreader(),
                            tls_directory=tls_dir)
        servers.append(server)
        return server

    yield settings, make, tls_dir
    for server in servers:
        server.stop()
    engines.shutdown()


def pinned(server: HostServer, token: str = TOKEN):
    return host_http_client(f"https://127.0.0.1:{server.lan_port}", token, server.lan_pin(), 5.0)


def test_lan_off_by_default_means_one_listener_and_no_certificate(env) -> None:
    settings, make, tls_dir = env
    server = make()
    server.start()
    assert server.lan_status == "off" and server.lan_port == 0
    assert server._lan_server is None and server._lan_sock is None
    assert not tls_dir.exists()  # not even the directory
    assert server.lan_pin() == ""
    assert httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5).status_code == 200


def test_the_default_bind_address_is_every_interface() -> None:
    assert server_mod.LAN_BIND_HOST == "0.0.0.0"  # noqa: S104
    assert server_mod.BIND_HOST == "127.0.0.1"


def test_lan_on_serves_https_with_the_pinned_certificate(env) -> None:
    settings, make, tls_dir = env
    server = make(lan_enabled=True)
    server.start()
    assert server.lan_status == "running" and server.lan_port == settings.host_lan_port_value()
    assert server.lan_pin() == tls.cert_pin(tls_dir / "host.crt") != ""
    with pinned(server) as client:
        assert client.get("/health").json()["app"] == "viska"
        assert client.get("/v1/models").status_code == 200
        assert pinned(server, "wrong").get("/v1/models").status_code == 401
    # TLS only: plain HTTP on the LAN port gets no answer
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"http://127.0.0.1:{server.lan_port}/health", timeout=3)
    # TLS 1.2 is the floor
    assert server._lan_server.config.ssl.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_the_proof_of_ownership_exists_on_loopback_only(env) -> None:
    _settings, make, _dir = env
    server = make(lan_enabled=True)
    server.start()
    nonce = "ab" * 32
    assert httpx.get(
        f"http://127.0.0.1:{server.port}/v1/local/proof?nonce={nonce}", timeout=5
    ).status_code == 200
    with pinned(server) as client:
        assert client.get(f"/v1/local/proof?nonce={nonce}").status_code == 404


def test_the_lan_app_has_no_proof_route_and_filters_its_peers() -> None:
    def build(lan_flag: bool):
        return create_app(
            backend=None, settings_snapshot=HostSettings, token_provider=lambda: TOKEN,
            proofreader=QuietProofreader(), lan=lan_flag,
        )

    assert any(r.path == "/v1/local/proof" for r in build(False).routes)
    assert not any(r.path == "/v1/local/proof" for r in build(True).routes)

    async def ask(app, client_host):
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                 "method": "GET", "scheme": "https", "path": "/health", "raw_path": b"/health",
                 "query_string": b"", "headers": [], "client": (client_host, 5000),
                 "server": ("192.168.1.2", 8766)}
        await app(scope, receive, send)
        return sent[0]["status"]

    assert asyncio.run(ask(build(True), "203.0.113.7")) == 403  # public peer: refused
    assert asyncio.run(ask(build(True), "100.100.1.2")) == 403  # a tailnet peer: refused too


def test_a_busy_lan_port_never_stops_loopback(env) -> None:
    settings, make, _dir = env
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    try:
        server = make(lan_enabled=True, port=blocker.getsockname()[1])
        server.start()  # does not raise
        assert server.is_running and server.lan_status == "port_busy" and server.lan_port == 0
        assert httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5).status_code == 200
    finally:
        blocker.close()
    settings.hostLanPort = free_port()  # a free port later: the listener comes up
    assert server.sync_lan() == "running"
    assert httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5).status_code == 200


def test_the_lan_port_cannot_be_the_loopback_port(env) -> None:
    settings, make, _dir = env
    server = make(lan_enabled=True)
    shared = free_port()
    server._requested_port = shared  # the loopback listener takes this port ...
    settings.hostLanPort = shared  # ... and the LAN listener is asked for the same one
    server.start()
    assert server.lan_status == "port_busy"
    assert httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5).status_code == 200


def test_an_unreadable_certificate_is_a_status_not_a_crash(env) -> None:
    _settings, make, tls_dir = env
    tls.ensure(tls_dir)
    (tls_dir / "host.key").write_text("not a key")
    server = make(lan_enabled=True)
    server.start()
    assert server.lan_status == "cert_error" and server.lan_port == 0
    assert httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5).status_code == 200


def test_an_unwritable_certificate_directory_is_a_cert_error(env, tmp_path) -> None:
    settings, _make, _dir = env
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    settings.hostLanEnabled = True
    settings.hostLanPort = free_port()
    engines = EngineManager()
    server = HostServer(engines, settings, port=0, proofreader=QuietProofreader(),
                        tls_directory=blocker / "sub")
    try:
        server.start()
        assert server.lan_status == "cert_error"
    finally:
        server.stop()
        engines.shutdown()


def test_turning_lan_on_and_off_restarts_only_the_lan_listener(env) -> None:
    settings, make, tls_dir = env
    server = make()
    server.start()
    loopback_server = server._server
    settings.hostLanEnabled = True
    assert server.sync_lan() == "running"
    port = server.lan_port
    assert (tls_dir / "host.crt").is_file()
    settings.hostLanEnabled = False
    assert server.sync_lan() == "off" and server.lan_port == 0
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass
    assert server._server is loopback_server  # the loopback listener was never restarted
    assert httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5).status_code == 200


def test_changing_the_lan_port_moves_the_listener(env) -> None:
    settings, make, _dir = env
    server = make(lan_enabled=True)
    server.start()
    first = server.lan_port
    pin = server.lan_pin()
    settings.hostLanPort = free_port()
    assert server.sync_lan() == "running"
    assert server.lan_port == settings.host_lan_port_value() != first
    assert server.lan_pin() == pin  # same certificate: pairings survive a port change
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", first), timeout=1):
        pass


def test_sync_without_a_change_keeps_the_running_listener(env) -> None:
    _settings, make, _dir = env
    server = make(lan_enabled=True)
    server.start()
    running = server._lan_server
    assert server.sync_lan() == "running" and server._lan_server is running


def test_renewing_the_certificate_changes_the_pin_and_keeps_serving(env) -> None:
    _settings, make, _dir = env
    server = make(lan_enabled=True)
    server.start()
    old_pin = server.lan_pin()
    assert server.renew_certificate()
    assert server.lan_status == "running" and server.lan_pin() != old_pin
    with pinned(server) as client:
        assert client.get("/health").status_code == 200
    with host_http_client(
        f"https://127.0.0.1:{server.lan_port}", TOKEN, old_pin, 3.0
    ) as stale, pytest.raises(httpx.TransportError):
        stale.get("/health")  # an old pairing no longer matches


def test_stop_closes_both_listeners(env) -> None:
    _settings, make, _dir = env
    server = make(lan_enabled=True)
    server.start()
    loopback, lan_port = server.port, server.lan_port
    server.stop()
    assert server.lan_status == "off" and not server.is_running
    for port in (loopback, lan_port):
        with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
            pass


def test_websocket_over_the_lan_listener_with_the_pin(env) -> None:
    _settings, make, _dir = env
    server = make(lan_enabled=True)
    server.start()
    address = f"wss://127.0.0.1:{server.lan_port}/v1/dictate"
    socket_ = host_ws_connect(address, TOKEN, server.lan_pin(), 5)
    try:
        socket_.send('{"type":"cancel"}')
    finally:
        socket_.close()
    with pytest.raises(websocket.WebSocketBadStatusException) as refused:
        host_ws_connect(address, "wrong-token", server.lan_pin(), 5)
    assert refused.value.status_code == 401


def test_lan_settings_survive_the_settings_file(env, tmp_path) -> None:
    settings, _make, _dir = env
    settings.hostLanEnabled = True
    settings.hostLanPort = 9123
    settings.hostLanAddress = "192.168.4.5"
    reloaded = SettingsService(tmp_path / "config.json")
    assert (reloaded.host_lan_enabled_value(), reloaded.host_lan_port_value(),
            reloaded.host_lan_address_value()) == (True, 9123, "192.168.4.5")
    assert lan.effective_lan_address(reloaded.host_lan_address_value()) == "192.168.4.5"


def test_no_lan_work_happens_without_a_running_host(env) -> None:
    settings, make, tls_dir = env
    server = make(lan_enabled=True)
    assert server.sync_lan() == "off"  # not started: nothing to attach a listener to
    assert not tls_dir.exists()
