"""S3-3: usage tracker and µUSD pricing math."""

import json
from datetime import UTC, datetime

from viska.core.usage.pricing import estimate_uusd, load_pricing
from viska.core.usage.tracker import UsageTracker


class TestTracker:
    def test_record_and_daily_summary(self, tmp_path) -> None:
        tracker = UsageTracker(tmp_path / "usage.db")
        ts = datetime(2026, 6, 12, 10, 0, tzinfo=UTC)
        tracker.record("groq", "whisper-large-v3-turbo", audio_ms=60_000, ts=ts)
        tracker.record("groq", "whisper-large-v3-turbo", audio_ms=30_000, ts=ts)
        tracker.record("local", "kb-whisper-small-ggml-q5", audio_ms=10_000, ts=ts)
        rows = tracker.daily_summary()
        assert len(rows) == 2
        groq = next(r for r in rows if r.provider == "groq")
        assert groq.events == 2
        assert groq.audio_ms == 90_000
        assert groq.day == "2026-06-12"
        assert groq.cost_uusd is None  # no exact costs recorded
        tracker.close()

    def test_exact_costs_sum(self, tmp_path) -> None:
        tracker = UsageTracker(tmp_path / "usage.db")
        tracker.record("openrouter", "m", audio_ms=1000, cost_uusd=120)
        tracker.record("openrouter", "m", audio_ms=1000, cost_uusd=80)
        assert tracker.daily_summary()[0].cost_uusd == 200
        tracker.close()

    def test_purge(self, tmp_path) -> None:
        tracker = UsageTracker(tmp_path / "usage.db")
        tracker.record("local", "m", audio_ms=1)
        tracker.purge()
        assert tracker.daily_summary() == []
        tracker.close()


class TestPricing:
    def test_bundled_pricing_loads(self) -> None:
        pricing = load_pricing(user_path=None)
        assert pricing.snapshot == "2026-06-12"
        assert "groq" in pricing.providers
        assert pricing.disclaimer

    def test_audio_estimate_integer_math(self, tmp_path) -> None:
        pricing = load_pricing(user_path=tmp_path / "none.json")
        # 1 hour of Groq turbo at 40000 µUSD/h
        assert estimate_uusd(pricing, "groq", "whisper-large-v3-turbo",
                             audio_ms=3_600_000) == 40_000
        # 90 s → 40000 * 90/3600 = 1000 µUSD
        assert estimate_uusd(pricing, "groq", "whisper-large-v3-turbo",
                             audio_ms=90_000) == 1_000

    def test_token_estimate(self, tmp_path) -> None:
        pricing = load_pricing(user_path=tmp_path / "none.json")
        # gemini: 1M in @100000 + 0.5M out @400000 = 300000 µUSD
        assert estimate_uusd(pricing, "gemini", "gemini-2.5-flash-lite",
                             tokens_in=1_000_000, tokens_out=500_000) == 300_000

    def test_ollama_cloud_proofread_token_estimate(self, tmp_path) -> None:
        pricing = load_pricing(user_path=tmp_path / "none.json")
        # 1M in @300000 + 1M out @1200000 = 1500000 µUSD (peak, 2026-09-25)
        assert estimate_uusd(
            pricing, "ollama-cloud", "proofread:deepseek-v4.1-flash",
            tokens_in=1_000_000, tokens_out=1_000_000,
        ) == 1_500_000

    def test_ollama_cloud_kimi_k3_token_estimate(self, tmp_path) -> None:
        pricing = load_pricing(user_path=tmp_path / "none.json")
        # 1M in @3000000 + 1M out @15000000 = 18000000 µUSD (2026-12-13)
        assert estimate_uusd(
            pricing, "ollama-cloud", "proofread:kimi-k3",
            tokens_in=1_000_000, tokens_out=1_000_000,
        ) == 18_000_000

    def test_unknown_model_returns_none(self, tmp_path) -> None:
        pricing = load_pricing(user_path=tmp_path / "none.json")
        assert estimate_uusd(pricing, "groq", "unknown-model", audio_ms=1000) is None

    def test_user_override_wins(self, tmp_path) -> None:
        override = tmp_path / "pricing.user.json"
        override.write_text(json.dumps({
            "providers": {"groq": {"whisper-large-v3-turbo": {"audio_uusd_per_hour": 99}}}
        }))
        pricing = load_pricing(user_path=override)
        assert estimate_uusd(pricing, "groq", "whisper-large-v3-turbo",
                             audio_ms=3_600_000) == 99
