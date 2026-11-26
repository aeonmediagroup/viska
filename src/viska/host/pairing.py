"""Pairing link and QR code for a Viska host (host mode B5). Qt-free.

``viska-voice://pair?url=<public url>&token=<token>`` (both values URL-encoded)
carries everything a client needs; a host reachable on the local network adds
``&pin=cert-sha256:...`` (docs/HOST_PROTOCOL.md). The Android app scans it as a QR code;
the desktop client accepts it pasted into the host address field (``viska://`` is
accepted as an alias). The link contains the secret: callers show it only on
an explicit request and never log it.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

from viska.host.tls import parse_pin

PAIR_SCHEME = "viska-voice"
PAIR_SCHEMES = (PAIR_SCHEME, "viska")


@dataclass(frozen=True)
class PairLink:
    """What a pairing link carries. ``pin`` is None for a link without one."""

    url: str
    token: str
    pin: str | None = None


def build_pair_link(url: str, token: str, pin: str | None = None) -> str:
    link = f"{PAIR_SCHEME}://pair?url={quote(url, safe='')}&token={quote(token, safe='')}"
    if pin:
        link += f"&pin={quote(pin, safe='')}"
    return link


def parse_pair_link(text: str) -> PairLink | None:
    """The ``PairLink`` in ``text``, or None when it is not a pairing link.

    A link whose ``pin`` is invalid, or whose ``pin`` comes with an ``http`` url, is not
    a pairing link at all: it is never read as one without a pin.
    """
    try:
        parts = urlsplit(text.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in PAIR_SCHEMES or parts.netloc.lower() != "pair":
        return None
    query = parse_qs(parts.query, keep_blank_values=True)  # an empty pin is an invalid pin
    url = (query.get("url") or [""])[0].strip()
    token = (query.get("token") or [""])[0].strip()
    scheme = urlsplit(url).scheme
    if not token or scheme not in ("http", "https"):
        return None
    pin: str | None = None
    if "pin" in query:
        pin = query["pin"][0].strip()
        if len(query["pin"]) != 1 or parse_pin(pin) is None or scheme != "https":
            return None
    return PairLink(url, token, pin)


def qr_png_data_url(payload: str) -> str:
    """The QR code of ``payload`` as a ``data:image/png`` URL (pure Python: segno)."""
    import segno

    code = segno.make(payload, error="m", micro=False)
    return str(code.png_data_uri(scale=6, border=3, dark="#000000", light="#ffffff"))
