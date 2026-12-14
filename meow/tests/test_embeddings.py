import types

import pytest

import embeddings
from embeddings import Embedder, EmbeddingError, SemanticIndex, VectorStore
from fake_embedder import FakeEmbedder

@pytest.fixture
def store(tmp_path):
    s = VectorStore(tmp_path / "index" / "fake.sqlite")
    yield s
    s.close()


def embedded_texts(embedder):
    return [t for call in embedder.document_calls for t in call]


DOCS = [
    ("a.py", "def squash(values):\n    marker = set()\n    return values\n"),
    ("b.py", "def duplicate_all(values):\n    return values * 2  # twice\n"),
    ("c.py", "def title_case(text):\n    return text.title()\n"),
]


# ---- the HTTP client wrapper ----

def fake_client(handler):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return handler(kwargs)

    return types.SimpleNamespace(embeddings=types.SimpleNamespace(create=create)), calls


def reply(vectors):
    data = [types.SimpleNamespace(index=i, embedding=v) for i, v in enumerate(vectors)]
    return types.SimpleNamespace(data=list(reversed(data)))      # out of order on purpose


def test_documents_are_sent_as_passages_and_queries_as_queries():
    client, calls = fake_client(lambda kw: reply([[1.0, 0.0]] * len(kw["input"])))
    e = Embedder(client=client, model="some/model")
    e.embed_documents(["a", "b"])
    e.embed_query("q")
    assert calls[0]["extra_body"]["input_type"] == "passage" and calls[0]["input"] == ["a", "b"]
    assert calls[1]["extra_body"]["input_type"] == "query" and calls[1]["extra_body"]["truncate"] == "END"
    assert calls[0]["encoding_format"] == "float"


def test_results_are_put_back_in_input_order():
    client, _ = fake_client(lambda kw: reply([[1.0], [2.0], [3.0]]))
    assert Embedder(client=client, model="m").embed_documents(["a", "b", "c"]) == [[1.0], [2.0], [3.0]]


def test_the_code_model_gets_its_query_instruction_and_others_do_not():
    client, calls = fake_client(lambda kw: reply([[1.0]]))
    Embedder(client=client, model="nvidia/nv-embedcode-7b-v1").embed_query("find it")
    Embedder(client=client, model="nvidia/nv-embedqa-e5-v5").embed_query("find it")
    assert calls[0]["input"][0].startswith("Instruct: Retrieve code or text based on user query.")
    assert calls[0]["input"][0].endswith("find it")
    assert calls[1]["input"] == ["find it"]


def test_documents_are_sent_in_batches():
    client, calls = fake_client(lambda kw: reply([[1.0]] * len(kw["input"])))
    Embedder(client=client, model="m").embed_documents([str(i) for i in range(embeddings.BATCH * 2 + 1)])
    assert [len(c["input"]) for c in calls] == [embeddings.BATCH, embeddings.BATCH, 1]


def test_a_model_that_rejects_input_type_is_retried_without_it_and_remembered():
    def handler(kw):
        if "input_type" in kw["extra_body"]:
            raise RuntimeError("Error 400: unexpected field input_type")
        return reply([[1.0]] * len(kw["input"]))
    client, calls = fake_client(handler)
    e = Embedder(client=client, model="m")
    e.embed_documents(["a"])
    e.embed_documents(["b"])
    assert "input_type" in calls[0]["extra_body"]
    assert all("input_type" not in c["extra_body"] for c in calls[1:])
    assert len(calls) == 3                      # one failure, one retry, one later call that no longer tries it


def test_other_errors_become_embedding_errors():
    client, _ = fake_client(lambda kw: (_ for _ in ()).throw(RuntimeError("connection reset")))
    with pytest.raises(EmbeddingError, match="connection reset"):
        Embedder(client=client, model="m").embed_documents(["a"])


def test_a_wrong_number_of_vectors_is_an_error():
    client, _ = fake_client(lambda kw: reply([[1.0]]))
    with pytest.raises(EmbeddingError):
        Embedder(client=client, model="m").embed_documents(["a", "b"])


def test_no_api_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("MEOW_EMBED_API_KEY", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    with pytest.raises(EmbeddingError, match="API key"):
        Embedder(model="m").embed_query("x")


# ---- the vector store ----

def test_vectors_survive_a_round_trip(store):
    store.put_many({"k1": [0.5, -0.25, 1.0]})
    assert list(store.get_many(["k1", "missing"])["k1"]) == [0.5, -0.25, 1.0]
    assert "missing" not in store.get_many(["k1", "missing"])


def test_the_key_depends_on_the_model_and_the_text():
    assert embeddings._key("m1", "x") != embeddings._key("m2", "x")
    assert embeddings._key("m1", "x") != embeddings._key("m1", "y")


# ---- the index ----

def test_unchanged_chunks_are_embedded_only_once(store):
    embedder = FakeEmbedder()
    index = SemanticIndex(embedder, store)
    index.search(DOCS, "remove duplicate entries")
    first = len(embedded_texts(embedder))
    index.search(DOCS, "something else entirely")
    assert first > 0 and len(embedded_texts(embedder)) == first


def test_only_changed_code_is_embedded_again(store):
    embedder = FakeEmbedder()
    index = SemanticIndex(embedder, store)
    index.search(DOCS, "q")
    before = len(embedded_texts(embedder))
    changed = [DOCS[0], DOCS[1], ("c.py", "def title_case(text):\n    return text.upper()\n")]
    index.search(changed, "q")
    assert len(embedded_texts(embedder)) == before + 1


def test_the_cache_is_shared_between_index_objects(tmp_path):
    path = tmp_path / "shared.sqlite"
    first = FakeEmbedder()
    SemanticIndex(first, VectorStore(path)).search(DOCS, "q")
    second = FakeEmbedder()
    SemanticIndex(second, VectorStore(path)).search(DOCS, "q")
    assert second.document_calls == []


def test_new_chunks_per_search_are_capped_and_the_rest_follow_later(store):
    embedder = FakeEmbedder()
    index = SemanticIndex(embedder, store, max_new=2)
    docs = [(f"f{i}.py", f"def f{i}():\n    return {i}\n") for i in range(5)]
    index.search(docs, "q")
    assert len(embedded_texts(embedder)) == 2
    index.search(docs, "q")
    index.search(docs, "q")
    assert len(embedded_texts(embedder)) == 5


def test_chunks_that_look_like_secrets_are_never_sent(store):
    embedder = FakeEmbedder()
    secret = "def connect():\n    return 'nvapi-" + "A1b2C3d4" * 6 + "'\n"
    docs = DOCS + [("secret.py", secret)]
    hits = SemanticIndex(embedder, store).search(docs, "q")
    assert all("nvapi-" not in text for text in embedded_texts(embedder))
    assert "secret.py" not in {h.path for h in hits}


def test_hits_are_one_per_file_and_most_similar_first(store):
    hits = SemanticIndex(FakeEmbedder(), store).search(DOCS, "remove repeated duplicate entries")
    assert [h.path for h in hits][0] == "a.py"
    assert len({h.path for h in hits}) == len(hits)
    top = hits[0]
    assert top.first_line == "def squash(values):" and (top.start, top.end) == (1, 3)


def test_an_empty_workspace_gives_no_hits(store):
    assert SemanticIndex(FakeEmbedder(), store).search([], "q") == []


# ---- switching it on and off ----

def test_it_is_off_by_default():
    assert embeddings.enabled() is False
    assert embeddings.default_index() is None


def test_it_can_be_switched_on_with_the_environment(monkeypatch):
    monkeypatch.setenv("MEOW_EMBEDDINGS", "1")
    index = embeddings.default_index()
    try:
        assert isinstance(index, SemanticIndex)
    finally:
        index.close()


def test_after_a_failure_it_stays_off_for_a_while(monkeypatch, capsys):
    monkeypatch.setenv("MEOW_EMBEDDINGS", "1")
    embeddings.note_failure(RuntimeError("boom"))
    assert embeddings.default_index() is None
    assert "boom" in capsys.readouterr().err
    embeddings.reset_state()
    assert embeddings.default_index() is not None


def test_the_index_file_lives_in_the_configured_folder_and_is_named_after_the_model(monkeypatch, tmp_path):
    monkeypatch.setenv("MEOW_INDEX_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MEOW_EMBED_MODEL", "nvidia/nv-embedcode-7b-v1")
    assert embeddings.index_path() == tmp_path / "cache" / "nvidia_nv-embedcode-7b-v1.sqlite"
