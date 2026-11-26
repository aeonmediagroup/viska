"""The self-signed certificate of the local-network listener, pins and the source filter."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import ssl
import stat
import sys
from pathlib import Path

import pytest

pytest.importorskip("cryptography")

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID  # noqa: E402

from viska.host import lan, tls  # noqa: E402

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def test_ensure_creates_certificate_and_key_once(tmp_path: Path) -> None:
    directory = tmp_path / "host-tls"
    cert_path, key_path = tls.ensure(directory)
    assert cert_path == directory / "host.crt" and key_path == directory / "host.key"
    first_cert, first_key = cert_path.read_bytes(), key_path.read_bytes()
    assert tls.ensure(directory) == (cert_path, key_path)  # nothing is overwritten
    assert cert_path.read_bytes() == first_cert and key_path.read_bytes() == first_key


@posix_only
def test_key_is_private_and_directory_is_0700(tmp_path: Path) -> None:
    directory = tmp_path / "host-tls"
    _cert, key = tls.ensure(directory)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_certificate_has_exactly_the_documented_shape(tmp_path: Path) -> None:
    cert_path, key_path = tls.ensure(tmp_path / "t")
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    assert isinstance(key, ec.EllipticCurvePrivateKey) and key.curve.name == "secp256r1"
    assert cert.public_key().public_numbers() == key.public_key().public_numbers()
    assert isinstance(cert.signature_hash_algorithm, hashes.SHA256)
    assert cert.issuer == cert.subject  # self-signed
    assert cert.not_valid_after_utc.isoformat() == "9999-12-31T23:59:59+00:00"
    extensions = {ext.oid: ext for ext in cert.extensions}
    assert set(extensions) == {
        x509.oid.ExtensionOID.BASIC_CONSTRAINTS,
        x509.oid.ExtensionOID.KEY_USAGE,
        x509.oid.ExtensionOID.EXTENDED_KEY_USAGE,
        x509.oid.ExtensionOID.SUBJECT_KEY_IDENTIFIER,
        x509.oid.ExtensionOID.SUBJECT_ALTERNATIVE_NAME,
    }
    basic = extensions[x509.oid.ExtensionOID.BASIC_CONSTRAINTS]
    assert basic.critical and basic.value.ca is False
    usage = extensions[x509.oid.ExtensionOID.KEY_USAGE]
    assert usage.critical and usage.value.digital_signature
    assert not usage.value.key_cert_sign and not usage.value.key_encipherment
    eku = extensions[x509.oid.ExtensionOID.EXTENDED_KEY_USAGE]
    assert not eku.critical and list(eku.value) == [ExtendedKeyUsageOID.SERVER_AUTH]
    assert not extensions[x509.oid.ExtensionOID.SUBJECT_KEY_IDENTIFIER].critical
    san = extensions[x509.oid.ExtensionOID.SUBJECT_ALTERNATIVE_NAME]
    assert not san.critical and san.value.get_values_for_type(x509.DNSName) == [
        "viska-host.invalid"
    ]
    assert san.value.get_values_for_type(x509.IPAddress) == []  # the pin is the identity


def test_renew_replaces_the_pair_and_changes_the_pin(tmp_path: Path) -> None:
    directory = tmp_path / "t"
    cert_path, _key = tls.ensure(directory)
    before = tls.cert_pin(cert_path)
    tls.renew(directory)
    assert tls.cert_pin(cert_path) != before
    assert sorted(p.name for p in directory.iterdir()) == ["host.crt", "host.key"]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(directory / "host.crt", directory / "host.key")  # still a pair


def test_a_lost_half_is_replaced_as_a_pair(tmp_path: Path) -> None:
    directory = tmp_path / "t"
    cert_path, key_path = tls.ensure(directory)
    key_path.unlink()
    tls.ensure(directory)
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert_path, key_path)


def test_pin_is_the_sha256_of_the_der_certificate(tmp_path: Path) -> None:
    cert_path, _key = tls.ensure(tmp_path / "t")
    der = ssl.PEM_cert_to_DER_cert(cert_path.read_text())
    pin = tls.pin_of(der)
    assert pin.startswith("cert-sha256:") and len(pin) == len("cert-sha256:") + 43
    assert "=" not in pin and "+" not in pin and "/" not in pin
    assert tls.parse_pin(pin) == hashlib.sha256(der).digest()
    assert tls.cert_pin(cert_path) == pin


GOOD = tls.pin_of(b"anything")


@pytest.mark.parametrize(
    "text",
    [
        "",
        GOOD.replace("cert-sha256:", "sha256/"),
        GOOD.replace("cert-sha256:", "CERT-SHA256:"),
        GOOD[:-1],  # 42 characters
        GOOD + "A",  # 44 characters
        GOOD[:-1] + "=",
        GOOD[:-1] + "+",  # standard alphabet, not base64url
        GOOD[:-1] + "/",
        "cert-sha256:" + "A" * 42 + "B",  # non-canonical: spare bits set in the last character
        "cert-sha256:" + "ä" * 43,
        " " + GOOD,
        None,
        42,
    ],
)
def test_parse_pin_rejects_everything_but_the_exact_format(text: object) -> None:
    assert tls.parse_pin(text) is None


def test_parse_pin_accepts_what_pin_of_makes() -> None:
    for sample in (b"", b"a", bytes(range(256))):
        digest = hashlib.sha256(sample).digest()
        assert tls.parse_pin(tls.pin_of(sample)) == digest
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert tls.pin_of(sample) == "cert-sha256:" + expected


def test_pin_helpers_do_not_import_cryptography() -> None:
    import subprocess

    code = (
        "import sys; from viska.host import tls; tls.parse_pin('x'); "
        "tls.pin_of(b'a'); assert 'cryptography' not in sys.modules"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


# -- addresses and the source filter ---------------------------------------------


def test_effective_address_prefers_the_override() -> None:
    assert lan.effective_lan_address("192.168.7.7") == "192.168.7.7"


@pytest.mark.parametrize(
    ("sockname", "expected"),
    [
        ("192.168.1.20", "192.168.1.20"),
        ("10.1.2.3", "10.1.2.3"),
        ("172.16.0.9", "172.16.0.9"),
        ("172.32.0.9", None),  # outside 172.16/12
        ("100.101.102.103", None),  # Tailscale / CGNAT
        ("169.254.3.4", None),
        ("127.0.0.1", None),
        ("203.0.113.5", None),  # public
    ],
)
def test_detect_lan_address_filters_what_it_finds(monkeypatch, sockname, expected) -> None:
    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def connect(self, address):
            assert address == ("192.0.2.1", 9)  # nothing is sent: UDP connect only

        def getsockname(self):
            return (sockname, 12345)

    monkeypatch.setattr(lan.socket, "socket", lambda *a, **kw: FakeSocket())
    assert lan.detect_lan_address() == expected


def test_detect_lan_address_without_a_route(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise OSError("network unreachable")

    monkeypatch.setattr(lan.socket, "socket", refuse)
    assert lan.detect_lan_address() is None
    assert lan.lan_url(None, 8766) == ""
    assert lan.lan_url("192.168.1.20", 8766) == "https://192.168.1.20:8766"


@pytest.mark.parametrize(
    ("peer", "allowed"),
    [
        ("10.0.0.1", True), ("10.255.255.255", True), ("172.16.0.1", True),
        ("172.31.255.255", True), ("192.168.1.1", True), ("169.254.1.1", True),
        ("127.0.0.1", True), ("::ffff:192.168.1.5", True),
        ("172.15.0.1", False), ("172.32.0.1", False), ("100.64.0.1", False),
        ("8.8.8.8", False), ("203.0.113.9", False), ("::1", False),
        ("fe80::1", False), ("2001:db8::1", False), ("not-an-ip", False), ("", False),
        (None, False),
    ],
)
def test_peer_ranges(peer, allowed) -> None:
    assert lan.is_lan_peer(peer) is allowed


async def _call(middleware, scope):
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request"}

    async def send(message):
        sent.append(message)

    await middleware(scope, receive, send)
    return sent


def _app_that_records(calls: list):
    async def app(scope, receive, send):
        calls.append(scope["type"])

    return app


def test_filter_refuses_a_public_peer_over_http() -> None:
    calls: list = []
    sent = asyncio.run(_call(
        lan.LanSourceFilter(_app_that_records(calls)),
        {"type": "http", "client": ("203.0.113.5", 4000), "path": "/health"},
    ))
    assert calls == []  # the app never saw the request
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 403


def test_filter_refuses_a_websocket_upgrade_with_403() -> None:
    calls: list = []
    sent = asyncio.run(_call(
        lan.LanSourceFilter(_app_that_records(calls)),
        {"type": "websocket", "client": ("8.8.8.8", 4000), "extensions": {}},
    ))
    assert calls == [] and sent == [{"type": "websocket.close", "code": 1008}]
    sent = asyncio.run(_call(
        lan.LanSourceFilter(_app_that_records(calls)),
        {"type": "websocket", "client": ("8.8.8.8", 4000),
         "extensions": {"websocket.http.response": {}}},
    ))
    assert sent[0]["type"] == "websocket.http.response.start" and sent[0]["status"] == 403


def test_filter_refuses_a_request_without_a_peer_address() -> None:
    calls: list = []
    sent = asyncio.run(_call(
        lan.LanSourceFilter(_app_that_records(calls)), {"type": "http", "client": None}
    ))
    assert calls == [] and sent[0]["status"] == 403


@pytest.mark.parametrize("scope_type", ["http", "websocket"])
def test_filter_lets_private_peers_through(scope_type) -> None:
    calls: list = []
    asyncio.run(_call(
        lan.LanSourceFilter(_app_that_records(calls)),
        {"type": scope_type, "client": ("192.168.1.9", 4000)},
    ))
    assert calls == [scope_type]


def test_filter_leaves_lifespan_alone() -> None:
    calls: list = []
    asyncio.run(_call(lan.LanSourceFilter(_app_that_records(calls)), {"type": "lifespan"}))
    assert calls == ["lifespan"]


def test_ensure_without_a_writable_directory_raises_oserror(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(OSError):
        tls.ensure(blocker / "sub")


def test_nothing_is_created_by_reading_pins(tmp_path: Path) -> None:
    assert tls.cert_pin(tmp_path / "missing.crt") is None
    assert os.listdir(tmp_path) == []
