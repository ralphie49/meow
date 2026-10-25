def shorten(text, limit=40):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def title_case(text):
    return " ".join(word.capitalize() for word in text.split())
