"""Command line: `python -m shopkeeper ...` and the `shopkeeper-report` script."""
import os
import sys
from pathlib import Path

from . import events
from ._compat import json
from .cart import Cart
from .catalog import Catalog
from .exporters import export
from .framework import click
from .money import split_evenly
from .reports.legacy import migrate_v1_rows
from .reports.summary import first_big_order, summarize
from .web import app


@click.command()
def show(path):
    for product in Catalog.from_file(Path(path)).visible():
        print(product)


@click.command(name="export")
def export_orders(path, fmt="csv"):
    rows = [line.split(",") for line in Path(path).read_text("utf-8").splitlines()]
    print(export(migrate_v1_rows(rows), fmt))


@click.command()
def split(amount, parts):
    print(*split_evenly(amount, int(parts)))


@click.command()
def refund(order_id):
    events.fire("order_refunded", {"id": order_id})


@click.command()
def request(method, path):
    print(app.dispatch(method, path))


@click.command()
def worker(task, *args):
    print(app.run_task(task, *args))


class Shell:
    """`python -m shopkeeper shell catalog.json add A1 2` adds two A1 to the cart."""

    def __init__(self, cart):
        self.cart = cart

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self, f"_cmd_{name}")

    def run(self, line):
        verb, *args = line.split()
        return getattr(self, verb)(*args)

    def _cmd_add(self, sku, qty="1"):
        self.cart.add(sku, int(qty))
        return len(self.cart)

    def _cmd_total(self):
        return self.cart.total()


def parse_legacy_csv(path):  # expect: dead
    with open(path, encoding="utf-8") as fh:
        return [line.rstrip("\n").split(";") for line in fh]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "shopkeeper.settings")
    events.load_hooks(Path("pyproject.toml"))
    if argv[:1] == ["shell"]:
        shell = Shell(Cart(Catalog.from_file(Path(argv[1]))))
        return shell.run(" ".join(argv[2:]))
    return click.invoke(argv)


def report_main():
    """Installed as `shopkeeper-report` by [project.scripts]."""
    orders = json.loads(sys.stdin.read())
    print(summarize(orders))
    print("largest:", first_big_order(orders, limit=1000))
