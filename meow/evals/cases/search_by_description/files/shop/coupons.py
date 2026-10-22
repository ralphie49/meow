VALID_CODES = {"WELCOME10": 0.10, "SPRING": 0.05}


def coupon_discount(code, total):
    rate = VALID_CODES.get(code.upper(), 0.0)
    return round(total * rate, 2)
