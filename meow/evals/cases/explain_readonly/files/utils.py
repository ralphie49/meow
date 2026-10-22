import re


def slugify(title):
    """Lowercase a title and join its words with hyphens."""
    words = re.findall(r"[a-z0-9]+", title.lower())
    return "-".join(words)


def chunk(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]
