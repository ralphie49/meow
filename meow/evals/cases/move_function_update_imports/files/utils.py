import re


def slugify(text):
    text = re.sub(r"[^a-z0-9]+", "-", text.lower())
    return text.strip("-")


def clamp(value, low, high):
    return max(low, min(high, value))
