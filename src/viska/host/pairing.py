"""Pairing link and QR code for a Viska host (host mode B5). Qt-free.

``viska-voice://pair?url=<public url>&token=<token>`` (both values URL-encoded)
carries everything a client needs. The Android app scans it as a QR code; the
desktop client accepts it pasted into the host address field (``viska://`` is
accepted as an alias). The link contains the secret: callers show it only on
an explicit request and never log it.
"""

from __future__ import annotations

from urllib.parse import parse_qs, quote, urlsplit

PAIR_SCHEME = "viska-voice"
PAIR_SCHEMES = (PAIR_SCHEME, "viska")


def build_pair_link(url: str, token: str) -> str:
    return f"{PAIR_SCHEME}://pair?url={quote(url, safe='')}&token={quote(token, safe='')}"


def parse_pair_link(text: str) -> tuple[str, str] | None:
    """(url, token) from a pairing link, or None when ``text`` is not one."""
    try:
        parts = urlsplit(text.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in PAIR_SCHEMES or parts.netloc.lower() != "pair":
        return None
    query = parse_qs(parts.query)
    url = (query.get("url") or [""])[0].strip()
    token = (query.get("token") or [""])[0].strip()
    if not token or urlsplit(url).scheme not in ("http", "https"):
        return None
    return url, token


def qr_png_data_url(payload: str) -> str:
    """The QR code of ``payload`` as a ``data:image/png`` URL (pure Python: segno)."""
    import segno

    code = segno.make(payload, error="m", micro=False)
    return str(code.png_data_uri(scale=6, border=3, dark="#000000", light="#ffffff"))
