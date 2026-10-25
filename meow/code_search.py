"""Ranked code search: BM25 over the files of the workspace.

search_codebase used to be a plain "does this exact text occur in the file" check that returned
file names only. That fails when the model words the query differently from the code, and it makes
the model open every file to see why it matched. This module ranks files by how well they match
the words of the query (BM25) and shows the matching lines with their line numbers.

Identifiers are split into words, so BULK_THRESHOLD, bulkThreshold and bulk_threshold all
become "bulk" and "threshold". A file that contains the whole query as exact text always ranks first.

Keyword search cannot connect "10% off" to `total *= 0.90`: the words have to appear. When meaning search is
turned on (MEOW_EMBEDDINGS=1, see embeddings.py), `search` also ranks code by embedding similarity and
merges the two rankings (reciprocal rank fusion), so a description in plain words can find code that
shares none of its words. If that fails for any reason, `search` falls back to the keyword ranking.
"""
import math
import os
import re

K1 = 1.5          # how quickly repeated words stop adding score
B = 0.75          # how much a long file is penalised
MAX_FILES = 8
LINES_PER_FILE = 3
MAX_LINE_CHARS = 120
EXACT_BONUS = 1000.0
SEMANTIC_FILES = 5        # at most this many files from the meaning ranking take part in the merge
SEMANTIC_MARGIN = 0.10    # ...and only those within this similarity of the best one
RRF_K = 10                # reciprocal rank fusion: a file at position i scores 1 / (RRF_K + i + 1) per ranking
SEMANTIC_TAG = "[similar in meaning]"
SEMANTIC_MIN_SIM = float(os.getenv("MEOW_EMBED_MIN_SIM") or 0.0)   # optional floor; scores differ per model, so off by default

STOPWORDS = frozenset(
    "a an and are as at be by do does for from has have how if in is it its of on or "
    "that the then there this to was were what when where which who with".split())

_WORD = re.compile(r"[A-Za-z]+|\d+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def tokenize(text):
    """Lower-case words of the text: identifiers are split at underscores and case changes,
    and a trailing plural 's' is dropped (units -> unit), the same way for code and for queries."""
    tokens = []
    for chunk in _WORD.findall(text):
        for part in _CAMEL.split(chunk):
            if not part:
                continue
            word = part.lower()
            if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
                word = word[:-1]
            tokens.append(word)
    return tokens


def query_terms(query):
    """The distinct, meaningful words of a query, in order."""
    seen = []
    for word in tokenize(query):
        if word not in STOPWORDS and word not in seen:
            seen.append(word)
    return seen


def _idf(total, containing):
    return math.log(1.0 + (total - containing + 0.5) / (containing + 0.5))


def _best_lines(text, terms, phrase):
    scored = []
    for number, line in enumerate(text.splitlines(), 1):
        hit = len(set(tokenize(line)) & terms)
        if phrase and phrase in line.lower():
            hit += len(terms) + 1
        if hit:
            scored.append((-hit, number, line.strip()))
    best = sorted(scored)[:LINES_PER_FILE]
    return [(number, line) for _, number, line in sorted(best, key=lambda item: item[1])]


def _keyword_ranking(documents, query):
    """([(score, path, text)] best first, set of query terms, normalised phrase)."""
    phrase = " ".join(query.lower().split())
    terms = query_terms(query)
    if not terms and not phrase:
        return [], set(), phrase
    term_set = set(terms)

    docs = []
    for path, text in documents:
        tokens = tokenize(text) + tokenize(path)       # file names carry meaning too
        docs.append((path, text, tokens))
    if not docs:
        return [], term_set, phrase
    average = sum(len(tokens) for _, _, tokens in docs) / len(docs) or 1.0

    containing = {term: sum(1 for _, _, tokens in docs if term in tokens) for term in terms}

    ranked = []
    for path, text, tokens in docs:
        score = 0.0
        if terms:
            counts = {}
            for token in tokens:
                if token in term_set:
                    counts[token] = counts.get(token, 0) + 1
            for term, count in counts.items():
                norm = count * (K1 + 1) / (count + K1 * (1 - B + B * len(tokens) / average))
                score += _idf(len(docs), containing[term]) * norm
        if phrase and phrase in " ".join(text.lower().split()):
            score += EXACT_BONUS
        if score > 0:
            ranked.append((-score, path, text))
    ranked.sort()
    return [(-negative, path, text) for negative, path, text in ranked], term_set, phrase


def _render(entries, total_files, max_files):
    """entries: [(path, [(label, text, tag)])] already cut to max_files."""
    lines = []
    for path, shown_lines in entries:
        lines.append(path)
        for label, text, tag in shown_lines:
            shown = text if len(text) <= MAX_LINE_CHARS else text[:MAX_LINE_CHARS] + "..."
            lines.append(f"  {label}: {shown}" + (f"  {tag}" if tag else ""))
    if total_files > max_files:
        lines.append(f"... and {total_files - max_files} more matching files. "
                     "Search with more specific words to narrow it down.")
    return "\n".join(lines)


def rank(documents, query, max_files=MAX_FILES):
    """Keyword (BM25) search. documents: list of (relative_path, text). Returns the reply text for the model."""
    ranked, term_set, phrase = _keyword_ranking(documents, query)
    if not ranked:
        return "No match found"
    entries = [(path, [(str(number), line, "") for number, line in _best_lines(text, term_set, phrase)])
               for _, path, text in ranked[:max_files]]
    return _render(entries, len(ranked), max_files)


def _semantic_candidates(hits):
    if not hits:
        return []
    best = hits[0].sim
    if best < SEMANTIC_MIN_SIM:
        return []
    return [hit for hit in hits[:SEMANTIC_FILES] if best - hit.sim <= SEMANTIC_MARGIN]


def rank_hybrid(documents, query, hits, max_files=MAX_FILES):
    """Merge the keyword ranking with `hits` (embeddings.Hit, most similar first)."""
    ranked, term_set, phrase = _keyword_ranking(documents, query)
    keyword_pos = {path: i for i, (_, path, _) in enumerate(ranked)}
    texts = {path: text for _, path, text in ranked}
    exact = {path for score, path, _ in ranked if score >= EXACT_BONUS}
    candidates = _semantic_candidates(hits)
    semantic_pos = {hit.path: i for i, hit in enumerate(candidates)}
    paths = set(keyword_pos) | set(semantic_pos)
    if not paths:
        return "No match found"

    def score(path):
        total = 1.0 if path in exact else 0.0
        if path in keyword_pos:
            total += 1.0 / (RRF_K + keyword_pos[path] + 1)
        if path in semantic_pos:
            total += 1.0 / (RRF_K + semantic_pos[path] + 1)
        return total

    order = sorted(paths, key=lambda p: (-score(p), keyword_pos.get(p, len(ranked)), p))
    entries = []
    for path in order[:max_files]:
        shown = []
        if path in keyword_pos:
            shown = [(number, str(number), line, "") for number, line in _best_lines(texts[path], term_set, phrase)]
        if path in semantic_pos:
            hit = candidates[semantic_pos[path]]
            if not any(number == hit.start for number, _, _, _ in shown):
                # always show the function's first line (its name), even when a keyword line inside it is shown
                inside = any(hit.start <= number <= hit.end for number, _, _, _ in shown)
                label = str(hit.start) if inside else f"{hit.start}-{hit.end}"
                shown.append((hit.start, label, hit.first_line, SEMANTIC_TAG))
        shown.sort(key=lambda item: item[0])
        entries.append((path, [(label, text, tag) for _, label, text, tag in shown]))
    return _render(entries, len(paths), max_files)


def search(documents, query, max_files=MAX_FILES, index=None):
    """What search_codebase calls: keyword search, plus meaning search when it is turned on and working."""
    if not query.strip():
        return "No match found"
    if index is None:
        import embeddings
        index = embeddings.default_index()
    if index is None:
        return rank(documents, query, max_files)
    try:
        hits = index.search(documents, query)
    except Exception as exc:                  # no key, no network, bad model name, rate limit ...
        import embeddings
        embeddings.note_failure(exc)
        return rank(documents, query, max_files)
    finally:
        index.close()
    result = rank_hybrid(documents, query, hits, max_files)
    pending = getattr(index, "pending", 0)
    if pending and isinstance(pending, int):
        result += (f"\n(Meaning search has not indexed {pending} chunks yet; "
                   "search again in a moment for fuller results.)")
    return result