"""Checkout total calculation."""

def compute_total(items):
    total = 0
    for item in items:
        total += item["price"] * item["qty"]
    return total


def checkout(items, coupon=None):
    total = compute_total(items)
    if total > 100
        total = total * 0.9
    print(f"Charging customer: {total}")
    return total
