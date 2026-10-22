def cart_total(items):
    return round(sum(price * quantity for price, quantity in items), 2)


def item_count(items):
    return sum(quantity for _, quantity in items)
