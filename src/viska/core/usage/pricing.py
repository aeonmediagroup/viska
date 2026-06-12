"""Cost estimates in integer µUSD (decision D5: floats are banned on money).

pricing.json stores integer µUSD-per-hour / µUSD-per-Mtok so estimates
stay in integer arithmetic end to end. A pricing.user.json in the XDG
config dir overrides per provider/model. Estimates are exactly that —
the UI always shows the snapshot date and the disclaimer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import platformdirs

BUNDLED_PRICING = Path(__file__).parent.parent.parent / "data" / "pricing.json"

MS_PER_HOUR = 3_600_000
TOKENS_PER_MTOK = 1_000_000


@dataclass(frozen=True)
class Pricing:
    snapshot: str
    disclaimer: str
    providers: dict[str, dict[str, dict[str, int]]]


def user_pricing_path() -> Path:
    return Path(platformdirs.user_config_dir("viska")) / "pricing.user.json"


def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_pricing(user_path: Path | None = None) -> Pricing:
    bundled = _read(BUNDLED_PRICING)
    user = _read(user_path or user_pricing_path())
    providers: dict[str, dict[str, dict[str, int]]] = {}
    for source in (bundled.get("providers") or {}, user.get("providers") or {}):
        for provider, models in source.items():
            if not isinstance(models, dict):
                continue
            slot = providers.setdefault(provider, {})
            for model, prices in models.items():
                if isinstance(prices, dict):
                    slot[model] = {
                        k: int(v) for k, v in prices.items() if isinstance(v, (int, float))
                    }
    return Pricing(
        snapshot=str(bundled.get("snapshot", "")),
        disclaimer=str(bundled.get("disclaimer", "")),
        providers=providers,
    )


def estimate_uusd(
    pricing: Pricing,
    provider: str,
    model: str,
    audio_ms: int = 0,
    tokens_in: int = 0,
    tokens_out: int = 0,
) -> int | None:
    """Integer µUSD estimate, or None when no price is known."""
    prices = pricing.providers.get(provider, {}).get(model)
    if not prices:
        return None
    total = 0
    known = False
    per_hour = prices.get("audio_uusd_per_hour")
    if per_hour is not None:
        total += audio_ms * per_hour // MS_PER_HOUR
        known = True
    per_mtok_in = prices.get("uusd_per_mtok_in")
    if per_mtok_in is not None:
        total += tokens_in * per_mtok_in // TOKENS_PER_MTOK
        known = True
    per_mtok_out = prices.get("uusd_per_mtok_out")
    if per_mtok_out is not None:
        total += tokens_out * per_mtok_out // TOKENS_PER_MTOK
        known = True
    return total if known else None
