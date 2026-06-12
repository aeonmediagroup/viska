"""Display-only currency conversion with a visible rate date (D5).

frankfurter.dev (ECB) is primary, open.er-api.com the fallback (its
terms require an attribution link — shown in the usage dialog). Rates
cache for a calendar day; a failed refresh falls back to the stale
cache and says so.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import platformdirs

CURRENCIES = ("USD", "SEK", "EUR")

FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest?base=USD&symbols=SEK,EUR"
ERAPI_URL = "https://open.er-api.com/v6/latest/USD"


@dataclass(frozen=True)
class Rates:
    rate_date: str  # the provider's rate date, always shown next to amounts
    rates: dict[str, float]  # currency → units per USD
    stale: bool = False


def default_cache_path() -> Path:
    return Path(platformdirs.user_cache_dir("viska")) / "rates.json"


class CurrencyConverter:
    def __init__(
        self,
        cache_path: Path | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._cache_path = cache_path or default_cache_path()
        self._transport = transport

    def _fetch(self) -> Rates | None:
        with httpx.Client(timeout=10.0, transport=self._transport) as client:
            try:
                data = client.get(FRANKFURTER_URL).raise_for_status().json()
                return Rates(
                    rate_date=str(data["date"]),
                    rates={k: float(v) for k, v in data["rates"].items()},
                )
            except Exception:
                pass
            try:
                data = client.get(ERAPI_URL).raise_for_status().json()
                rates = data["rates"]
                return Rates(
                    rate_date=str(data.get("time_last_update_utc", ""))[:16],
                    rates={c: float(rates[c]) for c in ("SEK", "EUR") if c in rates},
                )
            except Exception:
                return None

    def _read_cache(self) -> tuple[str, Rates] | None:
        try:
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            return raw["fetched_on"], Rates(raw["rate_date"], raw["rates"])
        except Exception:
            return None

    def _write_cache(self, fetched_on: str, rates: Rates) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(
                json.dumps(
                    {
                        "fetched_on": fetched_on,
                        "rate_date": rates.rate_date,
                        "rates": rates.rates,
                    }
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def get_rates(self) -> Rates | None:
        """Today's cached rates, else a fresh fetch, else stale cache."""
        today = datetime.now(UTC).date().isoformat()
        cached = self._read_cache()
        if cached is not None and cached[0] == today:
            return cached[1]
        fresh = self._fetch()
        if fresh is not None:
            self._write_cache(today, fresh)
            return fresh
        if cached is not None:
            return Rates(cached[1].rate_date, cached[1].rates, stale=True)
        return None

    def convert_uusd(self, uusd: int, currency: str) -> tuple[float, str] | None:
        """(amount, rate_date) for display only; storage stays integer µUSD."""
        if currency == "USD":
            return uusd / 1_000_000, ""
        rates = self.get_rates()
        if rates is None or currency not in rates.rates:
            return None
        suffix = " (stale)" if rates.stale else ""
        return uusd / 1_000_000 * rates.rates[currency], rates.rate_date + suffix
