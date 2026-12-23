from decimal import Decimal

import pytest

from shopkeeper.catalog import Catalog, Product


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: takes more than a second")


@pytest.fixture
def sample_catalog():
    return Catalog([Product("A1", "Apple", Decimal("0.50")), Product("B2", "Bread", Decimal("2.20"))])
