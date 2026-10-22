from app import is_text


def test_text():
    assert is_text("hi")


def test_not_text():
    assert not is_text(5)
