import shutil
from pathlib import Path

import pytest

import code_search
import embeddings
from embeddings import SemanticIndex, VectorStore
from file_tools import FileTools
from fake_embedder import FakeEmbedder

CASE_FILES = Path(__file__).resolve().parent.parent / "evals" / "cases" / "search_no_overlap" / "files"
QUERY = "remove duplicate entries from a list keeping the first occurrence of each"


@pytest.fixture
def index(tmp_path):
    idx = SemanticIndex(FakeEmbedder(), VectorStore(tmp_path / "i.sqlite"))
    yield idx


DOCS = [
    ("a.py", "def squash(values):\n    marker = set()\n    return values\n"),
    ("b.py", "def duplicate_all(values):\n    return values * 2  # twice\n"),
    ("c.py", "def title_case(text):\n    return text.title()\n"),
]


def test_a_file_that_shares_no_words_with_the_query_is_found_by_meaning(index):
    assert "a.py" not in code_search.rank(DOCS, "remove repeated entries")
    out = code_search.search(DOCS, "remove repeated entries", index=index)
    assert "a.py" in out
    assert "1-3: def squash(values):  [similar in meaning]" in out


def test_files_found_by_both_rankings_get_their_keyword_lines_and_come_first(index):
    docs = DOCS + [("d.py", "# remove repeated entries\ndef cleanup(values):\n    return squash(values)\n")]
    out = code_search.search(docs, "remove repeated entries squash", index=index).splitlines()
    assert out[0] == "d.py" and "a.py" in out


def test_an_exact_phrase_still_ranks_first(index):
    docs = DOCS + [("note.txt", "remove repeated entries here\n")]
    assert code_search.search(docs, "remove repeated entries here", index=index).splitlines()[0] == "note.txt"


def test_without_an_index_it_is_the_keyword_search(monkeypatch):
    assert code_search.search(DOCS, "title case") == code_search.rank(DOCS, "title case")


def test_when_meaning_search_fails_the_keyword_answer_is_returned(capsys):
    class Broken:
        closed = False
        def search(self, documents, query):
            raise RuntimeError("endpoint down")
        def close(self):
            self.closed = True
    broken = Broken()
    out = code_search.search(DOCS, "title case", index=broken)
    assert out == code_search.rank(DOCS, "title case")
    assert broken.closed and "endpoint down" in capsys.readouterr().err
    assert embeddings._cooldown_until > 0


def test_a_blank_query_matches_nothing(index):
    assert code_search.search(DOCS, "   ", index=index) == "No match found"


def test_a_query_with_no_keyword_match_can_still_return_meaning_matches_and_they_are_tagged(index):
    # Meaning search always ranks something, so it never says "No match found" by itself: the tag is how
    # the model can tell a guess from a keyword hit.
    out = code_search.search(DOCS, "zebra", index=index)
    shown = [line for line in out.splitlines() if line.startswith("  ")]
    assert shown and all(line.endswith(code_search.SEMANTIC_TAG) for line in shown)


def test_only_files_close_to_the_best_meaning_match_take_part(index):
    out = code_search.search(DOCS, "remove repeated unique dedupe", index=index)
    assert "c.py" not in out


# ---- the eval case's workspace, through FileTools ----

@pytest.fixture
def toolkit(tmp_path):
    if not CASE_FILES.is_dir():
        pytest.skip("the search_no_overlap eval case is not installed")
    root = tmp_path / "workspace"
    shutil.copytree(CASE_FILES, root)
    return root


def test_the_eval_case_really_has_no_word_overlap(toolkit):
    tools = FileTools(toolkit)
    for query in ("duplicate entries", "remove duplicates from a list", "first occurrence", "unique", "dedupe"):
        assert "toolkit/core.py" not in tools.search_codebase(query), query


def test_keyword_search_only_returns_the_look_alikes_in_the_eval_case(toolkit):
    out = FileTools(toolkit).search_codebase(QUERY).splitlines()
    files = [line for line in out if not line.startswith(("  ", "..."))]
    assert set(files) == {"toolkit/entries.py", "toolkit/lists.py", "toolkit/occurrences.py"}


def test_meaning_search_puts_the_right_function_in_the_answer(toolkit, tmp_path, monkeypatch):
    monkeypatch.setenv("MEOW_EMBEDDINGS", "1")
    idx = SemanticIndex(FakeEmbedder(), VectorStore(tmp_path / "i.sqlite"))
    monkeypatch.setattr(embeddings, "default_index", lambda: idx)
    out = FileTools(toolkit).search_codebase(QUERY)
    assert "toolkit/core.py" in out
    assert "def squash(values):  [similar in meaning]" in out


def test_protected_files_are_not_sent_for_embedding(tmp_path, monkeypatch):
    root = tmp_path / "w"
    root.mkdir()
    (root / ".env").write_text("NVIDIA_API_KEY=secret-value\n")
    (root / "a.py").write_text("def f():\n    return 1\n")
    embedder = FakeEmbedder()
    idx = SemanticIndex(embedder, VectorStore(tmp_path / "i.sqlite"))
    monkeypatch.setattr(embeddings, "default_index", lambda: idx)
    FileTools(root).search_codebase("anything")
    assert all("secret-value" not in t for call in embedder.document_calls for t in call)
