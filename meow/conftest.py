import os

import pytest

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("MEOW_ALLOWED_HOSTS", "testserver")  # Starlette's TestClient sends Host: testserver


@pytest.fixture(autouse=True)
def no_audit_log(monkeypatch):
    """The audit log is for real use. A developer who has MEOW_AUDIT_LOG set must not get every test run
    written into it; the tests that check the log set the variable themselves."""
    monkeypatch.delenv("MEOW_AUDIT_LOG", raising=False)


@pytest.fixture(autouse=True)
def no_embeddings(monkeypatch, tmp_path):
    """Tests must never call an embedding endpoint or write into the real vector cache. The tests that
    check meaning search turn it on themselves and give it a fake embedder."""
    for name in ("MEOW_EMBEDDINGS", "MEOW_EMBED_MODEL", "MEOW_EMBED_BASE_URL", "MEOW_EMBED_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MEOW_INDEX_DIR", str(tmp_path / "meow-index"))
    import embeddings
    embeddings.reset_state()


@pytest.fixture(autouse=True)
def no_call_retries(monkeypatch):
    """Tests that simulate a 429 must reach the case-level retry, not sleep inside the per-call one."""
    from evals import runner
    monkeypatch.setattr(runner, "CALL_RETRIES", 0)