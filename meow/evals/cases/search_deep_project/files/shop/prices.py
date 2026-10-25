def with_discount(price, percent):
    return round(price * (1 - percent / 100), 2)


def bulk_price(price, qty):
    return price * qty * (0.9 if qty >= 50 else 1)
