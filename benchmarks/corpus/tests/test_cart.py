import json  # expect: dead
from decimal import Decimal

import pytest

from shopkeeper.cart import Cart, Coupon
from shopkeeper.money import split_evenly


def _legacy_order():  # expect: dead
    return {"id": 1, "lines": [("A1", 2)]}


class FakeGateway:
    def charge(self, amount):
        return f"ref-{amount}"


def test_subtotal(sample_catalog):
    cart = Cart(sample_catalog)
    cart.add("A1", 2)
    assert cart.subtotal() == Decimal("1.00")


def test_checkout_empties_cart(sample_catalog):
    cart = Cart(sample_catalog)
    cart.add("B2")
    assert cart.checkout(FakeGateway(), Coupon("WELCOME", 10)).startswith("ref-")
    assert len(cart) == 0


@pytest.mark.slow
def test_split_evenly():
    assert sum(split_evenly(Decimal("10"), 3)) == Decimal("10")
