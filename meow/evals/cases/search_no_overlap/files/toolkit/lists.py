def duplicate_all(values):
    """Return every entry of a list twice, one after the other."""
    return [value for value in values for _ in range(2)]


def first_item(values):
    """Return the first item of a list, or None if the list is empty."""
    return values[0] if values else None


def last_item(values):
    """Return the last item of a list, or None if the list is empty."""
    return values[-1] if values else None
