def grow(amount, years, rate):
    return amount * (1 + rate) ** years


def double_after(rate):
    years = 0
    value = 1.0
    while value < 2:
        value *= 1 + rate
        years += 1
    return years
