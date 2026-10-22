from utils import clamp, slugify


def product_url(name):
    return "/shop/" + slugify(name)


def discount(price, percent):
    return price * (1 - clamp(percent, 0, 100) / 100)
