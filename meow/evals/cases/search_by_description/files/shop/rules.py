BULK_THRESHOLD = 50
BULK_RATE = 0.90


def price_for_quantity(unit_price, quantity):
    total = unit_price * quantity
    if quantity >= BULK_THRESHOLD:
        total *= BULK_RATE
    return round(total, 2)


def unit_label(quantity):
    return "unit" if quantity == 1 else "units"
