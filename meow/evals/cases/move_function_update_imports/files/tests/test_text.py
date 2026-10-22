from textutils import slugify


def test_slugify_basic():
    assert slugify("Hello, World!") == "hello-world"


def test_slugify_trims_dashes():
    assert slugify("  --Hi--  ") == "hi"
