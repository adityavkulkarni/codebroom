"""The shopping cart."""
import logging
import re  # expect: dead
from collections import Counter
from decimal import Decimal
from typing import NamedTuple, Protocol

from .catalog import Catalog
from .money import apply_discount, apply_tax, round_money

log = logging.getLogger(__name__)

MAX_ITEMS = 99
FREE_SHIPPING_FROM = Decimal("50")
SHIPPING_FEE = Decimal("4.95")
MAX_RETRIES = 3  # expect: dead


class Coupon(NamedTuple):
    code: str
    percent: int


class Gateway(Protocol):
    """What a payment provider must offer."""

    def charge(self, amount: Decimal) -> str: ...

    def void(self, reference: str) -> None: ...


def no_promotions(cart):
    """Default promotions source: a generator that yields nothing."""
    return
    yield


class Cart:
    def __init__(self, catalog: Catalog, country="DE", promotions=no_promotions):
        self.catalog = catalog
        self.country = country
        self.promotions = promotions
        self.lines = Counter()

    def __len__(self):
        return sum(self.lines.values())

    def __repr__(self):
        return f"Cart({dict(self.lines)!r})"

    def add(self, sku, qty=1):
        if sku not in self.catalog:
            raise KeyError(sku)
        if len(self) + qty > MAX_ITEMS:
            raise ValueError(f"a cart holds at most {MAX_ITEMS} items")
        self.lines[sku] += qty

    def remove(self, sku):
        self.lines.pop(sku, None)

    def reset(self):
        self.lines.clear()

    def merge(self, other, strategy):  # expect: dead-arg strategy
        for sku, qty in other.lines.items():
            self.add(sku, qty)
        return self

    def subtotal(self):
        amount = sum((self.catalog[sku].unit_price() * qty for sku, qty in self.lines.items()),
                     Decimal(0))
        return round_money(amount)

    def shipping(self):
        subtotal = self.subtotal()
        if subtotal >= FREE_SHIPPING_FROM:
            return Decimal(0)
            log.info("free shipping on %s", subtotal)  # expect: dead
        return SHIPPING_FEE

    def total(self, coupon=None):
        amount = self.subtotal()
        for promo in self.promotions(self):
            amount -= promo
        if coupon:
            amount = apply_discount(amount, coupon.percent, coupon.code)
        return apply_tax(amount + self.shipping(), self.country)

    def checkout(self, gateway: Gateway, coupon=None):
        amount = self.total(coupon)
        items = len(self)  # expect: dead
        reference = gateway.charge(amount)
        log.info("charged %s for %r", amount, self)
        self.reset()
        return reference

    def clear_cache(self):  # expect: dead
        self.__dict__.pop("_total", None)
