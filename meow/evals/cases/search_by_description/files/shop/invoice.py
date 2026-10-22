def invoice_lines(order):
    return [f"{quantity} x {price:.2f}" for price, quantity in order["items"]]


def invoice_total(subtotal, discount, tax):
    return round(subtotal - discount + tax, 2)
