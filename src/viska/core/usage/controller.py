"""QML-facing usage dashboard: aggregates, estimates, currency display."""

from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.settings import SettingsService
from viska.core.usage.currency import CurrencyConverter
from viska.core.usage.pricing import Pricing, estimate_uusd, load_pricing
from viska.core.usage.tracker import UsageTracker


def _format_amount(amount: float, currency: str) -> str:
    decimals = 4 if amount < 0.01 else 2
    return f"{amount:.{decimals}f} {currency}"


class UsageController(QObject):
    rowsChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        tracker: UsageTracker,
        converter: CurrencyConverter | None = None,
        pricing: Pricing | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._tracker = tracker
        self._converter = converter or CurrencyConverter()
        self._pricing = pricing or load_pricing()
        self._rows: list[dict[str, Any]] = []
        self._total = ""
        self._rate_note = ""
        settings.displayCurrencyChanged.connect(lambda _c: self.refresh())

    @Slot()
    def refresh(self) -> None:
        # cast: PySide6 stubs type Property class attributes, not instance reads
        currency = cast(str, self._settings.displayCurrency)
        total_uusd = 0
        any_estimate = False
        rows: list[dict[str, Any]] = []
        rate_note = ""
        for row in self._tracker.daily_summary():
            cost_uusd = row.cost_uusd
            exact = cost_uusd is not None
            if cost_uusd is None:
                cost_uusd = estimate_uusd(
                    self._pricing, row.provider, row.model,
                    row.audio_ms, row.tokens_in, row.tokens_out,
                )
            cost_text = ""
            if cost_uusd is not None:
                total_uusd += cost_uusd
                any_estimate = any_estimate or not exact
                converted = self._converter.convert_uusd(cost_uusd, currency)
                if converted is not None:
                    amount, rate_date = converted
                    cost_text = _format_amount(amount, currency)
                    if rate_date:
                        rate_note = rate_date
            rows.append(
                {
                    "day": row.day,
                    "provider": row.provider,
                    "model": row.model,
                    "events": row.events,
                    "minutes": round(row.audio_ms / 60_000, 1),
                    "tokens": row.tokens_in + row.tokens_out,
                    "cost": cost_text,
                    "exact": exact,
                }
            )
        self._rows = rows
        total = self._converter.convert_uusd(total_uusd, currency)
        if total is not None:
            marker = "≈ " if any_estimate else ""
            self._total = marker + _format_amount(total[0], currency)
        else:
            self._total = ""
        self._rate_note = rate_note
        self.rowsChanged.emit()

    @Slot()
    def purge(self) -> None:
        self._tracker.purge()
        self.refresh()

    def _get_rows(self) -> list[dict[str, Any]]:
        return self._rows

    def _get_total(self) -> str:
        return self._total

    def _get_rate_note(self) -> str:
        return self._rate_note

    def _get_snapshot(self) -> str:
        return self._pricing.snapshot

    def _get_disclaimer(self) -> str:
        return self._pricing.disclaimer

    rows = Property("QVariantList", _get_rows, notify=rowsChanged)  # type: ignore[arg-type]
    totalText = Property(str, _get_total, notify=rowsChanged)
    rateNote = Property(str, _get_rate_note, notify=rowsChanged)
    pricingSnapshot = Property(str, _get_snapshot, constant=True)
    pricingDisclaimer = Property(str, _get_disclaimer, constant=True)
