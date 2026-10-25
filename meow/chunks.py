"""Splits files into chunks for meaning search (embeddings).

Python files get one chunk per top-level function or class (a big class is split into its methods).
Files in the other languages languages.py understands (JavaScript, TypeScript, Java, Go, Rust, C, C++, C#, PHP,
Kotlin, Swift, Scala, Ruby, shell ...) get one chunk per function, with the doc comment above it.
Everything else, and the code between functions, is cut into windows of lines. Each chunk's text starts
with a header line holding the file path, because a file name often says what the code is for.
"""
import ast
from dataclasses import dataclass

import languages

WINDOW_LINES = 30        # size of a window for non-Python files and for oversized functions
MAX_CHUNK_LINES = 60     # a function or class longer than this is cut into windows
MAX_CHUNK_CHARS = 2000   # what is sent for embedding is cut here


@dataclass(frozen=True)
class Chunk:
    path: str
    start: int           # first line, 1-based
    end: int             # last line
    text: str            # header + code: this is what gets embedded
    first_line: str      # shown to the model, normally the `def` line


def _first_line(lines):
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("@"):
            return stripped
    return ""


def _make(path, lines, start, end, first=None):
    body_lines = lines[start - 1:end]
    text = f"# {path}\n" + "\n".join(body_lines)
    return Chunk(path, start, end, text[:MAX_CHUNK_CHARS], first or _first_line(body_lines))


def _windows(path, lines, start, end):
    chunks = []
    for first in range(start, end + 1, WINDOW_LINES):
        last = min(first + WINDOW_LINES - 1, end)
        if any(line.strip() for line in lines[first - 1:last]):
            chunks.append(_make(path, lines, first, last))
    return chunks


def _split(path, lines, start, end, first=None):
    if end - start + 1 > MAX_CHUNK_LINES:
        return _windows(path, lines, start, end)
    return [_make(path, lines, start, end, first)]


def _definition_spans(tree, total):
    """(start, end) of every top-level function and class, and of the methods of a class that is too long."""
    spans = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        end = min(node.end_lineno or node.lineno, total)
        if isinstance(node, ast.ClassDef) and end - start + 1 > MAX_CHUNK_LINES:
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    first = min([method.lineno] + [d.lineno for d in method.decorator_list])
                    spans.append((first, min(method.end_lineno or method.lineno, total)))
        else:
            spans.append((start, end))
    return spans


def _from_ranges(path, lines, ranges):
    """One chunk per (start, end[, first_line]) range, and windows for whatever lines no range covers."""
    total = len(lines)
    covered = [False] * (total + 2)
    chunks = []
    for item in ranges:
        start, end = item[0], item[1]
        first = item[2] if len(item) > 2 else None
        for number in range(start, end + 1):
            covered[number] = True
        chunks.extend(_split(path, lines, start, end, first))
    number = 1
    while number <= total:                       # imports, constants, class headers: whatever no chunk covers
        if covered[number]:
            number += 1
            continue
        last = number
        while last + 1 <= total and not covered[last + 1]:
            last += 1
        chunks.extend(_windows(path, lines, number, last))
        number = last + 1
    return sorted(chunks, key=lambda c: (c.start, c.end))


def _python_chunks(path, text, lines):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    return _from_ranges(path, lines, _definition_spans(tree, len(lines)))


def _language_chunks(path, text, lines):
    """Function-sized chunks for the non-Python languages languages.py knows; None when it finds no function."""
    spans = languages.function_spans(path, text)
    if not spans:
        return None
    total = len(lines)
    ranges, previous_end = [], 0
    for span in sorted(spans, key=lambda s: (s.start, -s.end)):
        if span.start <= previous_end:           # a function inside another one stays in the outer chunk
            continue
        start = max(languages.doc_start(path, text, span), previous_end + 1)
        end = min(span.end, total)
        first = lines[span.start - 1].strip() if span.start - 1 < total else None
        ranges.append((start, end, first))
        previous_end = end
    return _from_ranges(path, lines, ranges)


def chunk_file(path, text):
    lines = text.splitlines()
    if not any(line.strip() for line in lines):
        return []
    if path.endswith(".py"):
        chunks = _python_chunks(path, text, lines)
        if chunks is not None:
            return chunks
    else:
        chunks = _language_chunks(path, text, lines)
        if chunks is not None:
            return chunks
    return _windows(path, lines, 1, len(lines))
