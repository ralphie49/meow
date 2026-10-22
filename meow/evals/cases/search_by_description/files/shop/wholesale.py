WHOLESALE_MINIMUM = 500
WHOLESALE_RATE = 0.80


def wholesale_price(unit_price, quantity):
    if quantity < WHOLESALE_MINIMUM:
        raise ValueError("wholesale orders start at 500 units")
    return round(unit_price * quantity * WHOLESALE_RATE, 2)
