"""Splits files into chunks for meaning search (embeddings).

Python files get one chunk per top-level function or class (a big class is split into its methods);
everything else, and the code between functions, is cut into windows of lines. Each chunk's text starts
with a header line holding the file path, because a file name often says what the code is for.
"""
import ast
from dataclasses import dataclass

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


def _make(path, lines, start, end):
    body_lines = lines[start - 1:end]
    text = f"# {path}\n" + "\n".join(body_lines)
    return Chunk(path, start, end, text[:MAX_CHUNK_CHARS], _first_line(body_lines))


def _windows(path, lines, start, end):
    chunks = []
    for first in range(start, end + 1, WINDOW_LINES):
        last = min(first + WINDOW_LINES - 1, end)
        if any(line.strip() for line in lines[first - 1:last]):
            chunks.append(_make(path, lines, first, last))
    return chunks


def _split(path, lines, start, end):
    if end - start + 1 > MAX_CHUNK_LINES:
        return _windows(path, lines, start, end)
    return [_make(path, lines, start, end)]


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


def _python_chunks(path, text, lines):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    total = len(lines)
    covered = [False] * (total + 2)
    chunks = []
    for start, end in _definition_spans(tree, total):
        for number in range(start, end + 1):
            covered[number] = True
        chunks.extend(_split(path, lines, start, end))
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


def chunk_file(path, text):
    lines = text.splitlines()
    if not any(line.strip() for line in lines):
        return []
    if path.endswith(".py"):
        chunks = _python_chunks(path, text, lines)
        if chunks is not None:
            return chunks
    return _windows(path, lines, 1, len(lines))
