"""Version 1 order files: still read on import, no longer written."""
from ..utils import text


def migrate_v1_rows(rows):
    import csv  # expect: dead

    return [(text.slugify(sku), int(qty), price) for sku, qty, price in rows]


def export_v1(orders):  # expect: dead
    return "\n".join(text.normalize_v1(o["customer"]) for o in orders)
