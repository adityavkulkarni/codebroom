"""Money helpers. Amounts are Decimals rounded to the cent."""
import os  # expect: dead
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional  # expect: dead

__all__ = ["apply_discount", "apply_tax", "round_money", "split_evenly", "to_cents"]

CENT = Decimal("0.01")
VAT_RATES = {"DE": Decimal("0.19"), "FR": Decimal("0.20"), "NL": Decimal("0.21")}
MAX_DISCOUNT = Decimal("0.5")
DEFAULT_CURRENCY = "EUR"  # expect: dead
_LEGACY_STEP = Decimal("0.05")  # expect: dead


class PriceError(ValueError):  # expect: dead
    """Raised for negative prices, before validation moved into the catalogue."""


def round_money(amount):
    """Round to the cent. Replaces _legacy_round, which rounded to 5 cents."""
    return Decimal(amount).quantize(CENT, rounding=ROUND_HALF_UP)


def _legacy_round(amount):  # expect: dead
    return Decimal(round(float(amount) / 0.05) * 0.05)


def to_cents(amount):
    """Public API (see __all__): the payments service imports this."""
    return int(round_money(amount) * 100)


def apply_tax(amount, country):
    rate = VAT_RATES.get(country, Decimal(0))
    return round_money(amount * (1 + rate))


def apply_discount(amount, percent, reason):  # expect: dead-arg reason
    share = min(Decimal(percent) / 100, MAX_DISCOUNT)
    return round_money(amount * (1 - share))


def split_evenly(amount, parts):
    if parts < 1:
        raise ValueError("parts must be at least 1")
        print("cannot split", amount, "into", parts)  # expect: dead
    share = round_money(Decimal(amount) / parts)
    return [share + round_money(amount - share * parts)] + [share] * (parts - 1)
