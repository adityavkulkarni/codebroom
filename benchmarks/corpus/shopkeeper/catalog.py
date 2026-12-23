"""Products and the catalogue."""
from __future__ import annotations

import functools
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Iterator, Protocol

from ._compat import json
from .money import round_money

if TYPE_CHECKING:
    from pathlib import Path

    from .cart import Cart  # expect: dead


class Status(Enum):
    ACTIVE = "active"
    HIDDEN = "hidden"
    DISCONTINUED = "discontinued"


class Priced(Protocol):
    def unit_price(self) -> Decimal: ...


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price: Decimal
    status: Status = Status.ACTIVE

    def unit_price(self) -> Decimal:
        return round_money(self.price)

    def __str__(self):
        return f"{self.name} ({self.sku}) {self.unit_price()}"


@dataclass
class ShippingQuote:  # expect: dead
    carrier: str
    cost: Decimal


class Catalog:
    def __init__(self, products: list[Product]):
        self._by_sku = {p.sku: p for p in products}

    @classmethod
    def from_file(cls, path: Path) -> Catalog:
        rows = json.loads(path.read_text("utf-8"))
        return cls([Product(r["sku"], r["name"], Decimal(r["price"]), Status(r.get("status", "active")))
                    for r in rows])

    @staticmethod
    def from_legacy_rows(rows):  # expect: dead
        return Catalog([Product(sku, name, Decimal(price)) for sku, name, price in rows])

    def __iter__(self) -> Iterator[Product]:
        return iter(self._by_sku.values())

    def __len__(self):
        return len(self._by_sku)

    def __contains__(self, sku):
        return sku in self._by_sku

    def __getitem__(self, sku):
        return self._by_sku[sku]

    def visible(self):
        return [p for p in self if p.status is Status.ACTIVE]

    def search(self, text):
        text = normalize_query(text)
        return [p for p in self.visible() if text in normalize_query(p.name)]

    def reset(self):  # expect: dead
        self._by_sku.clear()


@functools.lru_cache(maxsize=1024)
def normalize_query(text):
    return " ".join(text.lower().split())


@functools.lru_cache(maxsize=None)
def price_band(price):  # expect: dead
    return "budget" if price < 10 else "premium"


def cheapest(items: list[Priced]) -> Priced:
    return min(items, key=lambda item: item.unit_price())
