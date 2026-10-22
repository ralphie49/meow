FREE_SHIPPING_OVER = 50.0


def shipping_cost(weight_kg, zone):
    base = 4.0 if zone == "local" else 9.5
    return round(base + 0.8 * weight_kg, 2)


def ships_free(total):
    return total >= FREE_SHIPPING_OVER
