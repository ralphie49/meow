import code_search
import embeddings
from fake_embedder import FakeEmbedder

DOCS = [("a.py", "def squash(values):\n    marker = set()\n    return values\n"),
        ("b.py", "def first_item(values):\n    return values[0]\n")]


def _index(max_new):
    return embeddings.SemanticIndex(FakeEmbedder(), embeddings.VectorStore(":memory:"), max_new=max_new)


def test_pending_chunks_are_reported(tmp_path):
    index = embeddings.SemanticIndex(FakeEmbedder(), embeddings.VectorStore(tmp_path / "v.sqlite"), max_new=1)
    result = code_search.search(DOCS, "remove duplicate entries", index=index)
    assert "not indexed 1 chunks yet" in result


def test_no_pending_note_when_everything_is_indexed(tmp_path):
    index = embeddings.SemanticIndex(FakeEmbedder(), embeddings.VectorStore(tmp_path / "v.sqlite"), max_new=50)
    assert "not indexed" not in code_search.search(DOCS, "remove duplicate entries", index=index)


def test_similarity_floor_drops_weak_hits(monkeypatch):
    hits = [embeddings.Hit("a.py", 1, 2, "def a():", 0.30)]
    monkeypatch.setattr(code_search, "SEMANTIC_MIN_SIM", 0.5)
    assert code_search._semantic_candidates(hits) == []
    monkeypatch.setattr(code_search, "SEMANTIC_MIN_SIM", 0.0)
    assert code_search._semantic_candidates(hits) == hits


def test_retired_model_error_points_to_list(capsys):
    embeddings.note_failure(RuntimeError("404 model not found"))
    assert "--list" in capsys.readouterr().err
    embeddings.reset_state()
    embeddings.note_failure(RuntimeError("timeout"))
    assert "--list" not in capsys.readouterr().err
    embeddings.reset_state()


def test_default_model_matches_docstring():
    assert embeddings.DEFAULT_MODEL in embeddings.__doc__


def test_embedding_requests_have_a_short_timeout_and_one_retry():
    assert embeddings.REQUEST_TIMEOUT <= 30
    assert embeddings.MAX_RETRIES == 1
    # worst case before falling back to keyword search: (retries + 1) * timeout
    assert (embeddings.MAX_RETRIES + 1) * embeddings.REQUEST_TIMEOUT <= 60


def test_meaning_hit_shows_the_function_name_even_when_a_keyword_line_is_inside_it():
    documents = [("results.py", "def podium(entries):\n    return sorted(entries, reverse=True)[:3]\n"),
                 ("other.py", "def label(scores):\n    return 'three highest scores'\n")]
    hits = [embeddings.Hit("results.py", 1, 2, "def podium(entries):", 0.50)]
    out = code_search.rank_hybrid(documents, "sorted reverse", hits)
    assert "def podium(entries):" in out
    assert code_search.SEMANTIC_TAG in out