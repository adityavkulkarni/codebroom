"""Loyalty points: one point per euro spent."""
import logging

log = logging.getLogger(__name__)
PRIORITY = 10
POINTS_PER_EURO = 1


def configure(hooks):
    log.info("loyalty plugin loaded next to %d hook types", len(hooks))


def before_checkout(cart):
    cart.points = int(cart.subtotal()) * POINTS_PER_EURO


def after_checkout(cart, reference):
    log.info("order %s earned %d points", reference, cart.points)
