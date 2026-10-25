def invoice_total(lines, tax=0.18):
    subtotal = sum(price * qty for price, qty in lines)
    return round(subtotal * (1 + tax), 2)


def invoice_number(year, serial):
    return f"{year}-{serial:05d}"
