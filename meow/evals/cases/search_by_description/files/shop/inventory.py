RESTOCK_BELOW = 50


def needs_restock(stock, quantity_on_order=0):
    return stock + quantity_on_order < RESTOCK_BELOW


def reserve(stock, quantity):
    if quantity > stock:
        raise ValueError("not enough stock")
    return stock - quantity
