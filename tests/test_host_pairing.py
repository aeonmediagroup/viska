"""Host mode B5: the pairing link and its QR code."""

from __future__ import annotations

import base64
from urllib.parse import parse_qs, urlsplit

import pytest

from viska.host.pairing import PairLink, build_pair_link, parse_pair_link, qr_png_data_url

URL = "https://my-pc.tail1234.ts.net:8765"
TOKEN = "abc-DEF_123"


def test_link_has_the_documented_shape() -> None:
    link = build_pair_link(URL, TOKEN)
    assert link == (
        "viska-voice://pair?url=https%3A%2F%2Fmy-pc.tail1234.ts.net%3A8765"
        "&token=abc-DEF_123"
    )
    parts = urlsplit(link)
    assert parts.scheme == "viska-voice" and parts.netloc == "pair"
    assert parse_qs(parts.query) == {"url": [URL], "token": [TOKEN]}


def test_values_are_url_encoded() -> None:
    link = build_pair_link("https://h.ts.net:8765/a b?x=1&y=2", "t&k=1 +/")
    assert "&y=2" not in link and " " not in link
    assert parse_pair_link(link) == PairLink("https://h.ts.net:8765/a b?x=1&y=2", "t&k=1 +/")


@pytest.mark.parametrize("scheme", ["viska-voice", "viska", "VISKA-VOICE"])
def test_parse_accepts_both_schemes(scheme: str) -> None:
    link = build_pair_link(URL, TOKEN).replace("viska-voice", scheme, 1)
    assert parse_pair_link(f"  {link}\n") == PairLink(URL, TOKEN, None)


@pytest.mark.parametrize(
    "text",
    [
        "",
        URL,
        "viska-voice://pair",
        "viska-voice://pair?url=https%3A%2F%2Fh.ts.net",  # no token
        "viska-voice://pair?token=x",  # no url
        "viska-voice://pair?url=ftp%3A%2F%2Fh&token=x",  # not http(s)
        "viska-voice://other?url=https%3A%2F%2Fh.ts.net&token=x",
        "http://pair?url=https%3A%2F%2Fh.ts.net&token=x",
    ],
)
def test_parse_rejects_everything_else(text: str) -> None:
    assert parse_pair_link(text) is None


def test_qr_is_a_png_data_url() -> None:
    pytest.importorskip("segno")
    url = qr_png_data_url(build_pair_link(URL, TOKEN))
    assert url.startswith("data:image/png;base64,")
    png = base64.b64decode(url.split(",", 1)[1])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_qr_encodes_the_payload() -> None:
    segno = pytest.importorskip("segno")
    payload = build_pair_link(URL, TOKEN)
    code = segno.make(payload, error="m", micro=False)
    assert code.designator  # a real symbol (version + error level)
    assert qr_png_data_url(payload) != qr_png_data_url(payload + "x")
