"""S3-4: currency conversion — primary/fallback/cache/stale."""

import json

import httpx

from viska.core.usage.currency import CurrencyConverter


def frankfurter_ok(request: httpx.Request) -> httpx.Response:
    if "frankfurter" in request.url.host:
        return httpx.Response(200, json={
            "base": "USD", "date": "2026-06-11",
            "rates": {"EUR": 0.86678, "SEK": 9.5289},
        })
    raise AssertionError("fallback should not be hit")


class TestCurrency:
    def test_usd_needs_no_rates(self, tmp_path) -> None:
        conv = CurrencyConverter(tmp_path / "rates.json")
        assert conv.convert_uusd(1_500_000, "USD") == (1.5, "")

    def test_primary_fetch_and_daily_cache(self, tmp_path) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return frankfurter_ok(request)

        conv = CurrencyConverter(tmp_path / "rates.json", httpx.MockTransport(handler))
        amount, date = conv.convert_uusd(1_000_000, "SEK")
        assert round(amount, 4) == 9.5289
        assert date == "2026-06-11"
        conv.convert_uusd(1_000_000, "EUR")  # second call uses the cache
        assert calls["n"] == 1

    def test_fallback_to_erapi(self, tmp_path) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "frankfurter" in request.url.host:
                return httpx.Response(500)
            return httpx.Response(200, json={
                "time_last_update_utc": "Fri, 12 Jun 2026 00:02:31 +0000",
                "rates": {"SEK": 9.50, "EUR": 0.87},
            })

        conv = CurrencyConverter(tmp_path / "rates.json", httpx.MockTransport(handler))
        result = conv.convert_uusd(2_000_000, "SEK")
        assert result is not None
        assert result[0] == 19.0

    def test_offline_uses_stale_cache_with_marker(self, tmp_path) -> None:
        cache = tmp_path / "rates.json"
        cache.write_text(json.dumps({
            "fetched_on": "2020-01-01", "rate_date": "2019-12-31",
            "rates": {"SEK": 10.0, "EUR": 0.9},
        }))

        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline")

        conv = CurrencyConverter(cache, httpx.MockTransport(offline))
        amount, date = conv.convert_uusd(1_000_000, "SEK")
        assert amount == 10.0
        assert "stale" in date

    def test_total_failure_returns_none(self, tmp_path) -> None:
        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline")

        conv = CurrencyConverter(tmp_path / "rates.json", httpx.MockTransport(offline))
        assert conv.convert_uusd(1, "SEK") is None
