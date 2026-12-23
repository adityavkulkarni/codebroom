"""Order events. Handlers are named in pyproject.toml, not imported."""
import importlib
import logging
import tomllib
from functools import singledispatch
from pathlib import Path

from .cart import Cart

log = logging.getLogger(__name__)
HOOKS = {}
TIMEOUT_SECONDS = 30  # expect: dead


def load_hooks(pyproject: Path):
    table = tomllib.loads(pyproject.read_text("utf-8"))["tool"]["shopkeeper"]["hooks"]
    for event, target in table.items():
        module, _, name = target.partition(":")
        HOOKS[event] = getattr(importlib.import_module(module), name)


def fire(event, payload):
    handler = HOOKS.get(event)
    return handler(payload) if handler else None


def notify_warehouse(order):
    log.info("ship order %s", order["id"])


def handle_refund(order):
    log.info("refund order %s", order["id"])
    log_event("refund", order_id=order["id"])


def log_event(name, **extra):  # expect: dead-arg extra
    log.info("event: %s", name)


@singledispatch
def describe(payload):
    return repr(payload)


@describe.register
def _(payload: dict):
    return f"order {payload.get('id', '?')}"


@describe.register(Cart)
def _describe_cart(payload):
    return f"cart with {len(payload)} items"


def audit(event, payload, user=None):  # expect: dead-arg user
    log.info("%s: %s", event, describe(payload))
