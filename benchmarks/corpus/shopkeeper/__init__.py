"""shopkeeper: a small shop backend."""
from .cart import Cart, Coupon
from .catalog import Catalog, Product
from .money import apply_tax, round_money

__all__ = ["Cart", "Catalog", "Coupon", "Product", "apply_tax", "round_money"]
__version__ = "0.3.0"


def __getattr__(name):
    if name == "Basket":  # renamed to Cart in 0.3
        import warnings

        warnings.warn("shopkeeper.Basket is now shopkeeper.Cart", DeprecationWarning, stacklevel=2)
        return Cart
    raise AttributeError(f"module 'shopkeeper' has no attribute {name!r}")
