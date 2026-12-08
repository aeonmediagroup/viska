"""Connections from this app to a Viska host, with optional certificate pinning. Qt-free.

Every client of a host (Remote GPU engine, connection test, meeting transcription)
is built here, so the pin rule lives in one place (docs/HOST_PROTOCOL.md, "Pinned
connections"). Without a pin the clients are exactly the ordinary httpx and
websocket-client ones. With a pin the TLS handshake is completed and the SHA-256
of the server's leaf certificate is compared with the pin, in constant time,
before a single request byte (and so the token) is sent. Hostname, CA chain and
validity are not checked; HTTP proxies are bypassed.
"""

from __future__ import annotations

import hashlib
import hmac
import ssl
from typing import Any
from urllib.parse import urlsplit

import httpx

from viska.host.tls import parse_pin

# Longest client proofreading prompt a host accepts. Hosts that do not advertise
# `max_prompt_chars` in /health accept 4,000 characters and answer bad_request to
# anything longer, so a longer prompt must not be sent to them.
LEGACY_MAX_PROMPT_CHARS = 4_000
MAX_PROMPT_CHARS = 16_000


def host_prompt_limit(health: dict[str, Any]) -> int:
    """The client prompt limit a host advertises, or the legacy limit."""
    value = health.get("max_prompt_chars")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return LEGACY_MAX_PROMPT_CHARS


class PinMismatch(ssl.SSLCertVerificationError):
    """The host's certificate does not match the pin of the pairing."""


def find_pin_mismatch(error: BaseException | None) -> PinMismatch | None:
    """The ``PinMismatch`` behind ``error`` (httpx and websocket-client wrap it), if any."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, PinMismatch):
            return error
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    return None


class PinnedContext(ssl.SSLContext):
    """Client TLS context that accepts exactly the certificate whose SHA-256 is the pin."""

    def __new__(cls, pin_digest: bytes) -> PinnedContext:  # noqa: ARG004
        return super().__new__(cls, ssl.PROTOCOL_TLS_CLIENT)

    def __init__(self, pin_digest: bytes) -> None:
        super().__init__()
        self._pin_digest = bytes(pin_digest)
        self.check_hostname = False
        self.verify_mode = ssl.CERT_NONE
        self.minimum_version = ssl.TLSVersion.TLSv1_2

    def wrap_socket(self, sock: Any, *args: Any, **kwargs: Any) -> ssl.SSLSocket:
        kwargs["do_handshake_on_connect"] = True  # the pin is checked before any byte is sent
        wrapped = super().wrap_socket(sock, *args, **kwargs)
        try:
            der = wrapped.getpeercert(binary_form=True)
            matches = bool(der) and hmac.compare_digest(
                hashlib.sha256(der or b"").digest(), self._pin_digest
            )
        except BaseException:
            wrapped.close()
            raise
        if not matches:
            wrapped.close()
            raise PinMismatch("the host certificate does not match the pairing pin")
        return wrapped

    def wrap_bio(self, *args: Any, **kwargs: Any) -> ssl.SSLObject:
        # Async/BIO transports would skip the check above; a pinned context never uses them.
        raise PinMismatch("a pinned context supports blocking sockets only")


def pinned_context(pin: str) -> PinnedContext:
    digest = parse_pin(pin)
    if digest is None:
        raise ValueError("invalid pin")
    return PinnedContext(digest)


def _require_https(url: str) -> None:
    if urlsplit(url).scheme.lower() != "https":
        raise ValueError("a pinned host needs an https address")


def host_http_client(
    url: str,
    token: str,
    pin: str | None,
    timeout: Any,
    transport: httpx.BaseTransport | None = None,
    **kwargs: Any,
) -> httpx.Client:
    """An ``httpx.Client`` for a host. ``token`` may be empty (no ``Authorization`` header).

    With ``pin`` the client verifies the pin (``ValueError`` unless ``url`` is https and
    the pin valid). Extra ``kwargs`` (for example ``headers``) go to ``httpx.Client``.
    """
    headers = dict(kwargs.pop("headers", None) or {})
    if token:
        headers.setdefault("Authorization", f"Bearer {token}")
    options: dict[str, Any] = {"base_url": url, "timeout": timeout, "headers": headers, **kwargs}
    if transport is not None:
        options["transport"] = transport
    if pin:
        _require_https(url)
        options["verify"] = pinned_context(pin)
        options["trust_env"] = False
    return httpx.Client(**options)


def host_ws_connect(address: str, token: str, pin: str | None, timeout: float) -> Any:
    """A connected websocket-client socket to ``address`` (``ws://`` or ``wss://``)."""
    import websocket

    options: dict[str, Any] = {"timeout": timeout}
    if token:
        options["header"] = [f"Authorization: Bearer {token}"]
    if pin:
        if urlsplit(address).scheme.lower() != "wss":
            raise ValueError("a pinned host needs a wss address")
        options["sslopt"] = {"context": pinned_context(pin)}
        options["http_no_proxy"] = ["*"]
    return websocket.create_connection(address, **options)
