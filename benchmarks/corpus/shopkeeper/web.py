"""HTTP routes (Flask style) and background tasks (Celery style)."""
import time

from .cart import MAX_ITEMS, Coupon
from .catalog import Catalog, cheapest
from .events import audit, fire
from .framework import App
from .plugins import load as load_plugins
from .reports.summary import summarize, wait_for_report
from .utils.text import wrap

app = App("shopkeeper")
catalog = Catalog([])
PLUGIN_HOOKS = load_plugins()


@app.route("/products")
def list_products(query=""):
    found = catalog.search(query) if query else catalog.visible()
    return {"products": [str(p) for p in found], "cheapest": str(cheapest(found)) if found else None}


@app.route("/cart/add", methods=("POST",))
def add_to_cart(cart, sku, qty=1):
    try:
        cart.add(sku, int(qty))
    except ValueError as exc:  # expect: dead
        return {"error": f"a cart holds at most {MAX_ITEMS} items"}
    return {"items": len(cart)}


@app.route("/cart/remove", methods=("POST",))
def remove_from_cart(cart, sku):
    cart.remove(sku)
    return {"items": len(cart)}


@app.route("/cart/restore", methods=("POST",))
def restore_cart(cart, saved):
    return {"items": len(cart.merge(saved, strategy="sum"))}


@app.route("/checkout", methods=("POST",))
def checkout(cart, gateway, coupon=""):
    for hook in PLUGIN_HOOKS["before_checkout"]:
        hook(cart)
    code, _, percent = coupon.partition(":")
    reference = cart.checkout(gateway, Coupon(code, int(percent)) if code else None)
    for hook in PLUGIN_HOOKS["after_checkout"]:
        hook(cart, reference)
    fire("order_paid", {"id": reference})
    audit("checkout", cart)
    return {"reference": reference}


def receipt_text(order_id, total, email):
    shop = "Shopkeeper"
    greeting = "Thanks for your order"
    return "{greeting}, {email}!\n{shop} order {order_id}: {total}".format(**locals())


@app.task
def send_receipt(order_id, total, email):
    body = "\n".join(wrap(receipt_text(order_id, total, email), width=60))
    sent_at = time.time()  # expect: dead
    return {"to": email, "body": body}


@app.task
def publish_report(queue):
    return summarize(wait_for_report(queue, poll=lambda: time.sleep(1)))
