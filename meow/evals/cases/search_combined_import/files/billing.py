from dates import parse_date


def due_date(invoice):
    return parse_date(invoice["due"])
