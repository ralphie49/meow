RESTOCKING_FEE = 0.10


def refund_amount(price, quantity, opened):
    refund = price * quantity
    if opened:
        refund -= refund * RESTOCKING_FEE
    return round(refund, 2)
