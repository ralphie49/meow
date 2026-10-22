from datetime import date


def new_order(customer_id, items):
    return {"customer": customer_id, "items": items, "placed": date.today().isoformat()}


def order_quantity(order):
    return sum(quantity for _, quantity in order["items"])
