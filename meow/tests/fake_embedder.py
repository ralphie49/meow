"""A stand-in for the embedding endpoint: vectors made of concept counts, so "similar in meaning" is
something the tests control. Used by test_embeddings.py and test_semantic_search.py."""
import code_search

CONCEPTS = [
    {"duplicate", "repeated", "unique", "squash", "marker", "dedupe", "remove", "entrie"},   # removing repeats
    {"twice", "double", "every"},                                                          # doubling
    {"first", "head", "initial"},
    {"title", "case", "capital"},
]


class FakeEmbedder:
    """Vectors made of concept counts, so 'similar in meaning' is something the tests control."""
    model = "fake-model"

    def __init__(self):
        self.document_calls = []
        self.query_calls = []

    def _vector(self, text):
        tokens = set(code_search.tokenize(text))
        return [float(len(tokens & concept)) for concept in CONCEPTS] + [0.01]

    def embed_documents(self, texts):
        self.document_calls.append(list(texts))
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        return self._vector(text)
