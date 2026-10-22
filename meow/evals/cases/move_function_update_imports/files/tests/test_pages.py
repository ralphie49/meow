from app import page_id
from blog import post_url
from shop import discount, product_url


def test_page_id():
    assert page_id("About Us") == "page-about-us"


def test_post_url():
    assert post_url("My First Post!") == "/blog/my-first-post"


def test_product_url():
    assert product_url("Red Shoes") == "/shop/red-shoes"


def test_discount_is_clamped():
    assert discount(200, 150) == 0.0
    assert discount(200, 50) == 100.0
