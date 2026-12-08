"""Pinned connections to a host (docs/HOST_PROTOCOL.md, "Pinned connections")."""

from __future__ import annotations

import re
import socket
import ssl
import threading
import time
from pathlib import Path

import httpx
import pytest
import websocket

pytest.importorskip("cryptography")

from viska.core import hostclient  # noqa: E402
from viska.core.hostclient import (  # noqa: E402
    PinMismatch,
    find_pin_mismatch,
    host_http_client,
    host_ws_connect,
    pinned_context,
)
from viska.host import tls  # noqa: E402

TOKEN = "SECRET-TOKEN-0123456789"


class RawTlsServer:
    """A TLS server that answers /health and counts every application byte it receives."""

    def __init__(self, cert: Path, key: Path) -> None:
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.app_bytes = b""
        self.handshakes = 0
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                connection, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(connection,), daemon=True).start()

    def _handle(self, connection: socket.socket) -> None:
        try:
            wrapped = self.context.wrap_socket(connection, server_side=True)
            self.handshakes += 1
            wrapped.settimeout(1.5)
            data = wrapped.recv(65536)
            self.app_bytes += data
            if data.startswith(b"GET /health"):
                wrapped.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
                )
            wrapped.close()
        except (OSError, ssl.SSLError):
            pass

    def settle(self) -> None:
        time.sleep(0.4)  # let the handler thread finish reading

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def identity(tmp_path):
    cert, key = tls.ensure(tmp_path / "server-tls")
    return cert, key, tls.cert_pin(cert)


@pytest.fixture
def raw_server(identity):
    cert, key, _pin = identity
    server = RawTlsServer(cert, key)
    yield server
    server.close()


def _other_pin() -> str:
    return tls.pin_of(b"another certificate")


def test_right_pin_lets_httpx_through(raw_server, identity) -> None:
    pin = identity[2]
    with host_http_client(f"https://127.0.0.1:{raw_server.port}", TOKEN, pin, 3.0) as client:
        assert client.get("/health").status_code == 200
    raw_server.settle()
    assert TOKEN in raw_server.app_bytes.decode("latin1")


def test_wrong_pin_sends_not_one_byte_with_httpx(raw_server) -> None:
    with host_http_client(
        f"https://127.0.0.1:{raw_server.port}", TOKEN, _other_pin(), 3.0
    ) as client, pytest.raises(httpx.TransportError) as caught:
        client.get("/health")
    assert find_pin_mismatch(caught.value) is not None  # even wrapped in httpx.ConnectError
    raw_server.settle()
    assert raw_server.handshakes >= 1  # the handshake itself was completed ...
    assert raw_server.app_bytes == b""  # ... but nothing, least of all the token, was sent


def test_wrong_pin_sends_not_one_byte_with_websocket_client(raw_server) -> None:
    with pytest.raises(Exception) as caught:  # noqa: PT011 - the exact type is the library's
        host_ws_connect(f"wss://127.0.0.1:{raw_server.port}/v1/dictate", TOKEN, _other_pin(), 3)
    assert find_pin_mismatch(caught.value) is not None
    raw_server.settle()
    assert raw_server.handshakes >= 1
    assert raw_server.app_bytes == b""


def test_right_pin_lets_websocket_client_send_its_upgrade(raw_server, identity) -> None:
    with pytest.raises(websocket.WebSocketException):  # the raw server never upgrades
        host_ws_connect(f"wss://127.0.0.1:{raw_server.port}/v1/dictate", TOKEN, identity[2], 3)
    raw_server.settle()
    assert b"GET /v1/dictate" in raw_server.app_bytes
    assert f"Bearer {TOKEN}" in raw_server.app_bytes.decode("latin1")


def test_a_reissued_certificate_no_longer_matches(tmp_path, identity) -> None:
    old_pin = identity[2]
    cert, key = tls.renew(tmp_path / "server-tls")
    server = RawTlsServer(cert, key)
    try:
        with host_http_client(
            f"https://127.0.0.1:{server.port}", TOKEN, old_pin, 3.0
        ) as client, pytest.raises(httpx.TransportError) as caught:
            client.get("/health")
        assert find_pin_mismatch(caught.value) is not None
        server.settle()
        assert server.app_bytes == b""
    finally:
        server.close()


def test_the_pinned_context_refuses_the_bio_path() -> None:
    context = pinned_context(_other_pin())
    with pytest.raises(PinMismatch):
        context.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO())


def test_the_pinned_context_is_strict_about_nothing_but_the_pin() -> None:
    context = pinned_context(_other_pin())
    assert context.verify_mode is ssl.CERT_NONE and context.check_hostname is False
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_pin_mismatch_is_found_through_cause_and_context() -> None:
    inner = PinMismatch("x")
    try:
        try:
            raise inner
        except PinMismatch as exc:
            raise httpx.ConnectError("wrapped") from exc
    except httpx.ConnectError as outer:
        assert find_pin_mismatch(outer) is inner
    try:
        try:
            raise inner
        except PinMismatch:
            raise RuntimeError("implicit chaining")  # noqa: B904 - __context__ is the point
    except RuntimeError as outer:
        assert find_pin_mismatch(outer) is inner
    assert find_pin_mismatch(ValueError("plain")) is None
    assert find_pin_mismatch(None) is None


def test_a_pin_needs_https_and_a_valid_pin() -> None:
    good = _other_pin()
    with pytest.raises(ValueError, match="https"):
        host_http_client("http://192.168.1.2:8766", TOKEN, good, 3.0)
    with pytest.raises(ValueError, match="invalid pin"):
        host_http_client("https://192.168.1.2:8766", TOKEN, "cert-sha256:short", 3.0)
    with pytest.raises(ValueError, match="wss"):
        host_ws_connect("ws://192.168.1.2:8766/v1/dictate", TOKEN, good, 3)


def test_without_a_pin_the_client_is_the_ordinary_one() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    with host_http_client(
        "https://gpu.tailnet.ts.net", TOKEN, None, 3.0, transport=httpx.MockTransport(handler)
    ) as client:
        client.get("/health")
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert str(seen[0].url) == "https://gpu.tailnet.ts.net/health"
    with host_http_client(
        "https://gpu.tailnet.ts.net", "", None, 3.0, transport=httpx.MockTransport(handler)
    ) as client:
        client.get("/health")
    assert "authorization" not in seen[1].headers  # an empty token sends no header


def test_a_pinned_client_ignores_proxy_environment(monkeypatch, raw_server, identity) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    with host_http_client(
        f"https://127.0.0.1:{raw_server.port}", TOKEN, identity[2], 3.0
    ) as client:
        assert client.get("/health").status_code == 200


# -- every connection to a host goes through hostclient ---------------------------------

SRC = Path(__file__).resolve().parent.parent / "src" / "viska"
# Calls that are not made to a Viska host: cloud engines and proofreaders (their own APIs),
# the model and speaker-model downloads, the exchange-rate lookup. (The loopback probes of
# this machine's own host service use ``httpx.get`` and are matched by neither pattern.)
# host/lan.py only reads the certificate of this machine's own background service on
# localhost; it sends no request and no token. core/engines/cohere.py talks only to its own
# CrispASR child process on 127.0.0.1 (random port, random key), never to a Viska host.
NOT_A_HOST = {
    "host/lan.py",
    "core/engines/cohere.py",
    "core/engines/cloud/base.py",
    "core/proofread/base.py",
    "core/models/downloader.py",
    "core/usage/currency.py",
}
PATTERN = re.compile(r"\bhttpx\.Client\(|\bcreate_connection\(")


def test_no_connection_to_a_host_is_built_outside_hostclient() -> None:
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(SRC).as_posix()
        if relative == "core/hostclient.py" or relative in NOT_A_HOST:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if PATTERN.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{relative}:{number}: {line.strip()}")
    assert offenders == [], "use host_http_client / host_ws_connect from viska.core.hostclient"


def test_the_allowlist_has_no_stale_entries() -> None:
    for relative in NOT_A_HOST:
        text = (SRC / relative).read_text(encoding="utf-8")
        assert PATTERN.search(text), f"{relative} no longer builds clients: drop it from NOT_A_HOST"
    assert hostclient.host_http_client and hostclient.host_ws_connect
