"""Meaning search for code: embeddings from an OpenAI-compatible endpoint, cached on disk.

Off unless MEOW_EMBEDDINGS=1. Settings (all optional):
  MEOW_EMBED_MODEL     default nvidia/llama-nemotron-embed-vl-1b-v2 (nvidia/nv-embedqa-e5-v5 also works). Models can get retired: if you see "not found" or "deprecated",
                       run `python embeddings.py --list` to see which embedding models your key can use now,
                       then set MEOW_EMBED_MODEL to one of them (the vector cache is kept per model)
  MEOW_EMBED_BASE_URL  default https://integrate.api.nvidia.com/v1
  MEOW_EMBED_API_KEY   default NVIDIA_API_KEY
  MEOW_INDEX_DIR       where vectors are cached, default ~/.meow/index (never inside the workspace)

What leaves your machine: the text of the code chunks and of the search queries, sent to the embedding endpoint.
Chunks that look like they contain a secret are never sent, and files Meow protects (.env, keys) are never read.

Self-check against the real endpoint:   python embeddings.py
List usable embedding models:           python embeddings.py --list
"""
import hashlib
import math
import os
import re
import sqlite3
import sys
import time
from array import array
from collections import namedtuple
from pathlib import Path

import chunks as chunker
import guardrails

DEFAULT_MODEL = "nvidia/llama-nemotron-embed-vl-1b-v2"
DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
QUERY_INSTRUCTION = "Instruct: Retrieve code or text based on user query.\nQuery: "
BATCH = 16                  # texts per request
MAX_NEW_PER_SEARCH = 200    # new chunks embedded per search; the rest follow on later searches
REQUEST_TIMEOUT = float(os.getenv("MEOW_EMBED_TIMEOUT") or 20)   # seconds per request; one bad request can no longer stall a search for minutes
MAX_RETRIES = 1
COOLDOWN_SECONDS = 120      # after a failure, use keyword search only for this long
QUERY_CACHE_SIZE = 128

Hit = namedtuple("Hit", "path start end first_line sim")


class EmbeddingError(Exception):
    pass


def enabled():
    return os.getenv("MEOW_EMBEDDINGS", "").strip().lower() in ("1", "true", "yes", "on")


def model_name():
    return os.getenv("MEOW_EMBED_MODEL") or DEFAULT_MODEL


def index_path(model=None):
    folder = Path(os.getenv("MEOW_INDEX_DIR") or Path.home() / ".meow" / "index")
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", model or model_name())
    return folder / f"{slug}.sqlite"


def _unit(vector):
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _key(model, text):
    return hashlib.sha256(f"{model}\0{text}".encode("utf-8")).hexdigest()


def _has_secret(text):
    return bool(guardrails.find_secret(text) or guardrails.find_outgoing_secrets(text))


class Embedder:
    """Calls /embeddings. Retries once without `input_type` or `truncate` if the model rejects them."""

    def __init__(self, client=None, model=None):
        self.model = model or model_name()
        self._client = client
        self._send = {"input_type": True, "truncate": True}

    @property
    def client(self):
        if self._client is None:
            try:
                from dotenv import load_dotenv
                load_dotenv()
            except ImportError:
                pass
            key = os.getenv("MEOW_EMBED_API_KEY") or os.getenv("NVIDIA_API_KEY")
            if not key:
                raise EmbeddingError("no API key: set NVIDIA_API_KEY or MEOW_EMBED_API_KEY")
            from openai import OpenAI
            self._client = OpenAI(api_key=key, base_url=os.getenv("MEOW_EMBED_BASE_URL") or DEFAULT_BASE_URL,
                                  max_retries=MAX_RETRIES, timeout=REQUEST_TIMEOUT)
        return self._client

    def _request(self, texts, kind):
        extra = {}
        if self._send["truncate"]:
            extra["truncate"] = "END"
        if self._send["input_type"]:
            extra["input_type"] = "query" if kind == "query" else "passage"
        try:
            response = self.client.embeddings.create(model=self.model, input=texts,
                                                     encoding_format="float", extra_body=extra)
        except EmbeddingError:
            raise
        except Exception as exc:
            message = str(exc).lower()
            for option in ("input_type", "truncate"):
                if self._send[option] and option in message:
                    self._send[option] = False
                    return self._request(texts, kind)
            raise EmbeddingError(f"{type(exc).__name__}: {exc}") from exc
        data = sorted(response.data, key=lambda item: item.index)
        vectors = [list(item.embedding) for item in data]
        if len(vectors) != len(texts) or len({len(v) for v in vectors}) != 1:
            raise EmbeddingError(f"asked for {len(texts)} embeddings, got {len(vectors)}")
        return vectors

    def embed_documents(self, texts):
        vectors = []
        for start in range(0, len(texts), BATCH):
            vectors.extend(self._request(texts[start:start + BATCH], "passage"))
        return vectors

    def embed_query(self, text):
        if "embedcode" in self.model.lower():
            text = QUERY_INSTRUCTION + text
        return self._request([text], "query")[0]


class VectorStore:
    """Vectors on disk, keyed by a hash of (model, chunk text), so unchanged code is never embedded twice."""

    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("CREATE TABLE IF NOT EXISTS vec (key TEXT PRIMARY KEY, data BLOB NOT NULL)")

    def get_many(self, keys):
        found = {}
        keys = list(keys)
        for start in range(0, len(keys), 500):
            part = keys[start:start + 500]
            marks = ",".join("?" * len(part))
            for key, blob in self.db.execute(f"SELECT key, data FROM vec WHERE key IN ({marks})", part):
                vector = array("f")
                vector.frombytes(blob)
                found[key] = vector
        return found

    def put_many(self, items):
        self.db.executemany("INSERT OR REPLACE INTO vec (key, data) VALUES (?, ?)",
                            [(key, array("f", vector).tobytes()) for key, vector in items.items()])
        self.db.commit()

    def close(self):
        self.db.close()


_query_cache = {}
_cooldown_until = 0.0


class SemanticIndex:
    def __init__(self, embedder, store, max_new=MAX_NEW_PER_SEARCH):
        self.embedder = embedder
        self.store = store
        self.max_new = max_new

    def close(self):
        self.store.close()

    def _vectors(self, documents):
        """[(chunk, vector)] for every chunk that has a vector, embedding new chunks (up to max_new) first."""
        chunks = []
        for path, text in documents:
            for chunk in chunker.chunk_file(path, text):
                if not _has_secret(chunk.text):
                    chunks.append(chunk)
        keys = [_key(self.embedder.model, c.text) for c in chunks]
        have = self.store.get_many(keys)
        todo, seen = [], set()
        for key, chunk in zip(keys, chunks):
            if key not in have and key not in seen:
                seen.add(key)
                todo.append((key, chunk))
        self.pending = max(0, len(todo) - self.max_new)
        todo = todo[:self.max_new]
        for start in range(0, len(todo), BATCH):
            batch = todo[start:start + BATCH]
            vectors = self.embedder.embed_documents([chunk.text for _, chunk in batch])
            units = {key: _unit(vector) for (key, _), vector in zip(batch, vectors)}
            self.store.put_many(units)
            for key, vector in units.items():
                have[key] = array("f", vector)
        return [(chunk, have[key]) for key, chunk in zip(keys, chunks) if key in have]

    def _query_vector(self, query):
        cache_key = (self.embedder.model, query)
        if cache_key not in _query_cache:
            if len(_query_cache) >= QUERY_CACHE_SIZE:
                _query_cache.clear()
            _query_cache[cache_key] = _unit(self.embedder.embed_query(query))
        return _query_cache[cache_key]

    pending = 0     # chunks not embedded yet after the last search (the per-search cap); the rest follow later

    def search(self, documents, query):
        """One Hit per file (its most similar chunk), most similar first."""
        indexed = self._vectors(documents)
        if not indexed:
            return []
        query_vector = self._query_vector(query)
        best = {}
        for chunk, vector in indexed:
            sim = _dot(query_vector, vector)
            current = best.get(chunk.path)
            if current is None or sim > current.sim:
                best[chunk.path] = Hit(chunk.path, chunk.start, chunk.end, chunk.first_line, sim)
        return sorted(best.values(), key=lambda hit: (-hit.sim, hit.path))


def default_index():
    """A SemanticIndex, or None when meaning search is off or recently failed."""
    if not enabled() or time.monotonic() < _cooldown_until:
        return None
    try:
        return SemanticIndex(Embedder(), VectorStore(index_path()))
    except Exception as exc:
        note_failure(exc)
        return None


def _model_hint(exc):
    text = str(exc).lower()
    if any(word in text for word in ("404", "410", "not found", "deprecat", "retired", "expired", "no longer")):
        return " This model may have been retired: run `python embeddings.py --list`, then set MEOW_EMBED_MODEL."
    return ""


def note_failure(exc):
    global _cooldown_until
    _cooldown_until = time.monotonic() + COOLDOWN_SECONDS
    print(f"[search] meaning search unavailable ({str(exc)[:200]}); using keyword search for {COOLDOWN_SECONDS}s."
          f"{_model_hint(exc)}", file=sys.stderr)


def list_models():
    """Names of the models the endpoint offers that look like embedding models."""
    embedder = Embedder()
    try:
        names = sorted(model.id for model in embedder.client.models.list())
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError(f"{type(exc).__name__}: {exc}") from exc
    return [name for name in names if any(word in name.lower() for word in ("embed", "retriev", "e5", "bge"))]


def reset_state():
    """For tests: forget the cooldown and the cached query vectors."""
    global _cooldown_until
    _cooldown_until = 0.0
    _query_cache.clear()


def _self_check():
    snippets = {
        "squash (removes repeats)": "def squash(values):\n    marker = set()\n    kept = []\n    for value in values:\n"
                                    "        if value in marker:\n            continue\n        marker.add(value)\n"
                                    "        kept.append(value)\n    return kept\n",
        "duplicate_all (doubles every entry)": "def duplicate_all(values):\n    return [v for v in values for _ in range(2)]\n",
        "first_item": "def first_item(values):\n    return values[0] if values else None\n",
        "title_case": "def title_case(text):\n    return ' '.join(w.capitalize() for w in text.split())\n",
    }
    query = "remove duplicate entries from a list, keeping the first occurrence of each"
    embedder = Embedder()
    print(f"model: {embedder.model}")
    started = time.time()
    docs = embedder.embed_documents(list(snippets.values()))
    query_vector = _unit(embedder.embed_query(query))
    print(f"dimensions: {len(docs[0])}, time for 5 texts: {time.time() - started:.1f}s")
    ranked = sorted(((_dot(query_vector, _unit(v)), name) for name, v in zip(snippets, docs)), reverse=True)
    print(f"query: {query}")
    for sim, name in ranked:
        print(f"  {sim:.3f}  {name}")
    if ranked[0][1].startswith("squash"):
        print("OK: the snippet that removes repeats ranks first.")
    else:
        print("WARNING: the endpoint works, but the right snippet did not rank first. "
              "Try another model with MEOW_EMBED_MODEL before relying on it.")


if __name__ == "__main__":
    try:
        if "--list" in sys.argv[1:]:
            found = list_models()
            print("\n".join(found) if found else "no embedding models listed for this key")
            print("\nset one with:  $env:MEOW_EMBED_MODEL = \"<name>\"   (PowerShell)  or  export MEOW_EMBED_MODEL=<name>")
        else:
            _self_check()
    except EmbeddingError as exc:
        sys.exit(f"Embedding endpoint failed: {exc}")