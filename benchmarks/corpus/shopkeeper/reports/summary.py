"""Order summaries for the daily report."""
import logging
import statistics
from collections import Counter

from .._compat import HAS_NUMPY, cache
from ..money import round_money

log = logging.getLogger(__name__)
TOP_N = 5


def summarize(orders):
    paid = []
    for order in orders:
        if order["status"] == "cancelled":
            continue
            log.debug("skipping cancelled order %s", order["id"])  # expect: dead
        paid.append(order)
    totals = [round_money(o["total"]) for o in paid]
    cancelled_count = len(orders) - len(paid)  # expect: dead
    return {
        "orders": len(paid),
        "revenue": sum(totals),
        "median": median(tuple(totals)) if totals else 0,
        "top_customers": Counter(o["customer"] for o in paid).most_common(TOP_N),
    }


@cache
def median(values):
    if HAS_NUMPY:
        import numpy

        return numpy.median(values)
    return statistics.median(values)


def first_big_order(orders, limit):
    found = None
    for order in orders:
        if order["total"] > limit:
            found = order
            break
            log.debug("big order %s", order["id"])  # expect: dead
    return found


def wait_for_report(queue, poll):
    while True:
        report = queue.get()
        if report is not None:
            return report
        log.debug("report not ready, waiting")
        poll()
    return None  # expect: dead


def build_weekly_digest(orders):  # expect: dead
    return "\n".join(_digest_row(o) for o in orders)


def _digest_row(order):  # expect: dead chain
    return f"{order['id']:>6} {_pad(order['status'])}"


def _pad(text, width=12):  # expect: dead chain
    return text.ljust(width)


class CsvSummaryWriter:  # expect: dead
    def __init__(self, path):
        self.path = path

    def write(self, summary):
        with open(self.path, "w", encoding="utf-8") as fh:
            for key, value in summary.items():
                fh.write(f"{key},{value}\n")
