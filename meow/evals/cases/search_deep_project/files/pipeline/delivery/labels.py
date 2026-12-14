def shipping_label(name, street, city):
    return f"{name}\n{street}\n{city}"


def parcel_weight(items):
    return sum(item["grams"] for item in items) / 1000
