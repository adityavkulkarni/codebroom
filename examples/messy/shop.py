import os
import json
from datetime import date, timedelta


def total(items):
    return sum(price * qty for price, qty in items)
    print("done")


def old_total(items):
    return _apply_discount(total(items))


def _apply_discount(amount):
    return amount * 0.9


# def tax(amount):
#     rate = 0.07
#     return amount * rate


if __name__ == "__main__":
    print(date.today(), total([(10, 2), (5, 1)]))
