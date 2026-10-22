"""Ranked code search: BM25 over the files of the workspace.

search_codebase used to be a plain "does this exact text occur in the file" check that returned
file names only. That fails when the model words the query differently from the code, and it makes
the model open every file to see why it matched. This module ranks files by how well they match
the words of the query (BM25) and shows the matching lines with their line numbers.

Identifiers are split into words, so BULK_THRESHOLD, bulkThreshold and bulk_threshold all
become "bulk" and "threshold". A file that contains the whole query as exact text always ranks first.

This is keyword search. It cannot connect "10% off" to `total *= 0.90`: the words have to appear.
"""
import math
import re

K1 = 1.5          # how quickly repeated words stop adding score
B = 0.75          # how much a long file is penalised
MAX_FILES = 8
LINES_PER_FILE = 3
MAX_LINE_CHARS = 120
EXACT_BONUS = 1000.0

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


def rank(documents, query, max_files=MAX_FILES):
    """documents: list of (relative_path, text). Returns the reply text for the model."""
    phrase = " ".join(query.lower().split())
    terms = query_terms(query)
    if not terms and not phrase:
        return "No match found"
    term_set = set(terms)

    docs = []
    for path, text in documents:
        tokens = tokenize(text) + tokenize(path)       # file names carry meaning too
        docs.append((path, text, tokens))
    if not docs:
        return "No match found"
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
    if not ranked:
        return "No match found"
    ranked.sort()

    lines = []
    for _, path, text in ranked[:max_files]:
        lines.append(path)
        for number, line in _best_lines(text, term_set, phrase):
            shown = line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + "..."
            lines.append(f"  {number}: {shown}")
    if len(ranked) > max_files:
        lines.append(f"... and {len(ranked) - max_files} more matching files. "
                     "Search with more specific words to narrow it down.")
    return "\n".join(lines)
