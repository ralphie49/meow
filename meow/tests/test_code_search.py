import shutil
from pathlib import Path

import pytest

import code_search
from file_tools import FileTools

CASE_FILES = Path(__file__).resolve().parent.parent / "evals" / "cases" / "search_by_description" / "files"


# ---- tokenize ----

def test_tokenize_splits_snake_camel_and_digits():
    assert code_search.tokenize("BULK_THRESHOLD") == ["bulk", "threshold"]
    assert code_search.tokenize("parseDate") == ["parse", "date"]
    assert code_search.tokenize("HTTPServer2") == ["http", "server", "2"]


def test_tokenize_folds_simple_plurals_the_same_way_for_code_and_query():
    assert code_search.tokenize("units") == code_search.tokenize("unit") == ["unit"]
    assert code_search.tokenize("class") == ["class"]


def test_query_terms_drop_stop_words_and_repeats():
    assert code_search.query_terms("the function that gives a discount discount") == ["function", "give", "discount"]


# ---- rank ----

DOCS = [
    ("a.py", "def price_for_quantity(q):\n    if q >= BULK_THRESHOLD:\n        return 1\n"),
    ("b.py", "def unrelated():\n    return 2\n"),
    ("c.py", "# discount rules\ndef discount(x):\n    return x\n"),
]


def test_no_match_message():
    assert code_search.rank(DOCS, "zebra") == "No match found"
    assert code_search.rank(DOCS, "") == "No match found"
    assert code_search.rank([], "anything") == "No match found"


def test_files_are_ranked_by_how_many_query_words_they_contain():
    out = code_search.rank(DOCS, "quantity bulk threshold").splitlines()
    assert out[0] == "a.py"
    assert "b.py" not in out and "c.py" not in out


def test_matching_lines_are_shown_with_line_numbers():
    out = code_search.rank(DOCS, "bulk threshold")
    assert "  2: if q >= BULK_THRESHOLD:" in out


def test_exact_text_ranks_first_even_if_another_file_matches_more_words():
    docs = [("many.py", "quantity quantity quantity unit unit"), ("exact.py", "total = unit * quantity\n")]
    assert code_search.rank(docs, "unit * quantity").splitlines()[0] == "exact.py"


def test_a_query_of_only_symbols_falls_back_to_exact_text():
    docs = [("a.py", "x -> y\n"), ("b.py", "plain\n")]
    out = code_search.rank(docs, "->")
    assert out.splitlines()[0] == "a.py" and "b.py" not in out


def test_long_result_lists_are_capped_and_say_so():
    docs = [(f"f{i}.py", "needle here\n") for i in range(12)]
    out = code_search.rank(docs, "needle")
    assert len([line for line in out.splitlines() if line.endswith(".py")]) == 8
    assert "and 4 more matching files" in out


def test_long_lines_are_shortened():
    out = code_search.rank([("a.py", "needle " + "x" * 500 + "\n")], "needle")
    assert max(len(line) for line in out.splitlines()) < 200


def test_file_names_count_as_words():
    docs = [("shop/quantity_pricing.py", "x = 1\n"), ("shop/other.py", "x = 1\n")]
    assert code_search.rank(docs, "pricing").splitlines()[0] == "shop/quantity_pricing.py"


def test_combined_python_import_search_finds_all_imported_symbols():
    docs = [
        ("shop.py", "from utils import clamp, slugify\n"),
        ("utils.py", "def clamp(x): pass\ndef slugify(x): pass\n"),
        ("unrelated.py", "def slugify(x): pass\n"),
    ]

    result = code_search.rank(docs, "from utils import slugify")

    assert result.splitlines()[0] == "shop.py"
    assert "from utils import clamp, slugify" in result


# ---- through FileTools, on the eval case's workspace ----

@pytest.fixture
def shop(tmp_path):
    if not CASE_FILES.is_dir():
        pytest.skip("the search_by_description eval case is not installed")
    root = tmp_path / "workspace"
    shutil.copytree(CASE_FILES, root)
    return FileTools(root)


def test_keywords_from_the_task_put_the_right_file_first(shop):
    first = shop.search_codebase("discount 50 units quantity").splitlines()[0]
    assert "BULK_THRESHOLD" in (shop.workspace / first).read_text()


def test_the_result_shows_the_lines_that_matched(shop):
    out = shop.search_codebase("bulk threshold 50")
    assert "BULK_THRESHOLD = 50" in out


def test_secrets_files_are_still_never_searched(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / ".env").write_text("NVIDIA_API_KEY=secret-value\n")
    (root / "a.py").write_text("print('hi')\n")
    assert FileTools(root).search_codebase("secret value") == "No match found"
