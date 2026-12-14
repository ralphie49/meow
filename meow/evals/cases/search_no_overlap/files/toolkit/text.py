def title_case(text):
    return " ".join(word.capitalize() for word in text.split())


def strip_tabs(text):
    return text.replace("\t", " ")


def shorten(text, limit):
    return text if len(text) <= limit else text[: limit - 3] + "..."
