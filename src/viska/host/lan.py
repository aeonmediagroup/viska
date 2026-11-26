"""The local-network listener's address and source filter (docs/HOST_PROTOCOL.md). Qt-free.

``detect_lan_address`` finds the IPv4 address the pairing link advertises,
``LanSourceFilter`` is the ASGI middleware that refuses every peer outside the
private ranges, so a host on a machine with a public interface is never served to
the internet even if the firewall would let a request through.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

# Peers served on the local-network listener: private, link-local and loopback ranges.
LAN_PEER_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8")
)
# Addresses the host advertises (never CGNAT/Tailscale, link-local or loopback).
_ADVERTISED_NETWORKS = LAN_PEER_NETWORKS[:3]
# A probe address in TEST-NET-1 (RFC 5737): connecting a UDP socket sends nothing.
_PROBE_ADDRESS = ("192.0.2.1", 9)

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def is_lan_peer(host: str | None) -> bool:
    """True when ``host`` is an IPv4 address inside ``LAN_PEER_NETWORKS``."""
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is None:
            return False
        address = address.ipv4_mapped
    return any(address in network for network in LAN_PEER_NETWORKS)


def is_advertisable(address: str) -> bool:
    """True for an IPv4 address in 10/8, 172.16/12 or 192.168/16."""
    try:
        parsed = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(parsed in network for network in _ADVERTISED_NETWORKS)


def detect_lan_address() -> str | None:
    """The private IPv4 address of the default-route interface, or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(_PROBE_ADDRESS)
            address = str(probe.getsockname()[0])
    except OSError:
        return None
    return address if is_advertisable(address) else None


def effective_lan_address(override: str = "") -> str | None:
    """``override`` when set, otherwise the detected address."""
    return override.strip() or detect_lan_address()


def probe_certificate(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bytes | None:
    """The DER certificate a TLS listener on ``host:port`` presents, or None.

    Used to see whether a background host service serves the local network. Nothing is
    sent after the handshake, and the certificate is only compared, never trusted.
    """
    import ssl

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw, \
                context.wrap_socket(raw) as wrapped:
            return wrapped.getpeercert(binary_form=True)
    except (OSError, ValueError):
        return None


def lan_url(address: str | None, port: int) -> str:
    """``https://<address>:<port>``; "" without an address."""
    return f"https://{address}:{port}" if address else ""


class LanSourceFilter:
    """ASGI middleware: HTTP gets 403, a WebSocket upgrade is refused with 403."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if client and is_lan_peer(client[0]):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"error": "forbidden"}).encode()
        headers = [(b"content-type", b"application/json"),
                   (b"content-length", str(len(body)).encode())]
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 403, "headers": headers})
            await send({"type": "http.response.body", "body": body})
        elif "websocket.http.response" in scope.get("extensions", {}):
            await send({"type": "websocket.http.response.start", "status": 403,
                        "headers": headers})
            await send({"type": "websocket.http.response.body", "body": body})
        else:  # uvicorn answers a close before accept with HTTP 403
            await send({"type": "websocket.close", "code": 1008})
