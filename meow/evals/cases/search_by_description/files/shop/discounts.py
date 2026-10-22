def loyalty_discount(points):
    """Return the discount rate for a customer's loyalty points."""
    if points >= 500:
        return 0.05
    return 0.0


def seasonal_discount(month):
    return 0.15 if month in (11, 12) else 0.0


def student_discount(price):
    return round(price * 0.9, 2)
