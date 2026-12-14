def refund_amount(paid, restocking_fee=0.1):
    return round(paid * (1 - restocking_fee), 2)
