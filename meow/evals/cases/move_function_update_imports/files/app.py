from utils import slugify


def page_id(title):
    return "page-" + slugify(title)
