"""Integer CNY microyuan tariff. Operator-supplied dated prices, never an online lookup."""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

MICRO = 1_000_000
POLICY_FILE = Path(__file__).resolve().parents[3] / "ops" / "voicepay" / "policy.json"


class LedgerError(ValueError):
    """Stable non-sensitive error code suitable for a test UI."""


def integer(value, *, minimum=0, maximum=10**15):
    if type(value) is not int or not minimum <= value <= maximum:
        raise LedgerError("invalid_amount")
    return value


@dataclass(frozen=True)
class Tariff:
    effective_date: str
    model: str
    rate_micro_per_10000: int

    def __post_init__(self):
        if date.fromisoformat(self.effective_date).isoformat() != self.effective_date:
            raise LedgerError("invalid_effective_date")
        if not self.model or len(self.model) > 80:
            raise LedgerError("invalid_model")
        integer(self.rate_micro_per_10000, minimum=1, maximum=10**10)


@dataclass(frozen=True)
class Policy:
    prices: tuple[Tariff, ...]
    minimum_topup_micro: int
    maximum_topup_micro: int
    topup_choices_yuan: tuple[int, ...]
    payer_daily_micro: int
    minor_daily_micro: int
    # None: no ceiling for the provider account as a whole.
    provider_monthly_micro: int | None
    warning_percent: int
    fee_mode: str
    fake_fee_bps: int
    refunds_enabled: bool
    # None: speech with an unknown outcome waits for the owner. A number: after so many hours the visitor gets the
    # money back and the site carries whatever the supplier billed.
    unknown_refund_hours: int | None = None

    def __post_init__(self):
        dates = [t.effective_date for t in self.prices]
        if not dates or len(set(dates)) != len(dates):
            raise LedgerError("invalid_price_schedule")
        integer(self.minimum_topup_micro, minimum=1)
        integer(self.maximum_topup_micro, minimum=self.minimum_topup_micro)
        if any(not self.minimum_topup_micro <= integer(yuan, minimum=1) * MICRO <= self.maximum_topup_micro
               for yuan in self.topup_choices_yuan):
            raise LedgerError("invalid_payment_policy")
        for amount in (self.payer_daily_micro, self.minor_daily_micro, self.provider_monthly_micro or 0):
            integer(amount)
        integer(self.warning_percent, minimum=1, maximum=100)
        integer(self.unknown_refund_hours or 1, minimum=1, maximum=720)
        integer(self.fake_fee_bps, maximum=10000)
        if self.fee_mode not in {"operator", "separate"} or type(self.refunds_enabled) is not bool:
            raise LedgerError("invalid_payment_policy")

    @classmethod
    def load(cls, path=POLICY_FILE):
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        prices = tuple(Tariff(**row) for row in settings.pop("prices"))
        settings["topup_choices_yuan"] = tuple(settings["topup_choices_yuan"])
        return cls(prices=prices, **settings)

    def current_tariff(self, day):
        tariffs = [t for t in self.prices if t.effective_date <= day]
        if not tariffs:
            raise LedgerError("no_effective_price")
        return max(tariffs, key=lambda t: t.effective_date)


def amount_for(billable_characters, rate_micro_per_10000):
    # Round to the next microyuan only if a future tariff cannot be expressed exactly.
    integer(billable_characters)
    integer(rate_micro_per_10000, minimum=1, maximum=10**10)
    return (billable_characters * rate_micro_per_10000 + 9999) // 10000


def billable_characters(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 10000:
        raise LedgerError("invalid_line_length")
    han = sum(
        unicodedata.name(ch, "").startswith(("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH"))
        or ch == "〇"
        for ch in text
    )
    return len(text) + han


def quote(text, policy, *, day=None):
    units = billable_characters(text)
    tariff = policy.current_tariff(day or datetime.now(UTC).date().isoformat())
    return {
        "characters": len(text),
        "billable_characters": units,
        "model": tariff.model,
        "rate_micro_per_10000": tariff.rate_micro_per_10000,
        "effective_date": tariff.effective_date,
        "amount_micro": amount_for(units, tariff.rate_micro_per_10000),
    }
