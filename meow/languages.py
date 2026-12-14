"""What Meow knows about languages other than Python: where comments are and where functions start and end.

Python files are handled with the `ast` module elsewhere. For everything else this module is a small,
dependency-free heuristic (no tree-sitter, nothing native to install), good enough to
  * split a file into function-sized chunks for meaning search (chunks.py), and
  * tell a comment-only edit from a code edit (docs_only.py).
It is deliberately cautious: when a file cannot be read reliably (an unterminated comment or string, an unknown
extension) the functions return None or [] and the callers fall back to the old behaviour.

Supported by extension: C-style languages (js jsx mjs cjs ts tsx java go rs c h cpp cc cxx hpp cs kt kts swift
scala dart php groovy m zig sol), hash-comment languages (rb sh bash pl r yml yaml toml ex exs jl nim cr) and dash-comment languages (lua sql).
Function boundaries are found for the brace languages above, Ruby (def ... end) and shell.
Known limits: regular-expression literals that contain quotes or // can confuse the comment scanner;
nested block comments (Rust, Swift) are not nested; Ruby heredocs are treated as ordinary lines.
"""
import os
import re
from dataclasses import dataclass

_C_STYLE = "js jsx mjs cjs ts tsx java go rs c h cpp cc cxx hpp cs kt kts swift scala dart php groovy m zig sol".split()
_HASH = "rb sh bash pl r yml yaml toml ex exs jl nim cr".split()
_DASH = "lua sql".split()

# extensions whose single quote is a character literal only ('a', '\n'), never a string, so Rust lifetimes
# like <'a> do not start a string
_CHAR_QUOTE = {"rs", "c", "h", "cpp", "cc", "cxx", "hpp", "cs", "java", "go", "kt", "kts", "swift", "scala", "m", "zig"}
_BACKTICK_STRINGS = {"js", "jsx", "mjs", "cjs", "ts", "tsx", "go", "sh", "bash"}
_BLOCK = {"lua": ("--[[", "]]"), "rb": ("=begin", "=end")}


def _ext(path):
    return os.path.splitext(str(path))[1].lower().lstrip(".")


def known(path):
    """True when this module can scan the file's comments."""
    ext = _ext(path)
    return ext in _C_STYLE or ext in _HASH or ext in _DASH


def _line_prefixes(ext):
    if ext in ("php",):
        return ("//", "#")
    if ext in _C_STYLE:
        return ("//",)
    if ext in _HASH:
        return ("#",)
    return ("--",)


def _block_pair(ext):
    if ext in _C_STYLE or ext == "sql":
        return ("/*", "*/")
    return _BLOCK.get(ext)


_CHAR_LITERAL = re.compile(r"'(?:\\[^'\n]{1,8}|[^\\'\n])'")


def scan(text, path, keep_strings=True):
    """Return (text_without_comments, ok). Comments become spaces and every newline is kept, so line numbers
    still match the original. With keep_strings=False the inside of every string is blanked as well, which makes
    braces and keywords inside strings invisible. ok is False when the file ends inside a comment or a string
    that can span lines: the result is then not reliable."""
    ext = _ext(path)
    if not known(path):
        return text, False
    prefixes = _line_prefixes(ext)
    block = _block_pair(ext)
    multi_quote = ext in _BACKTICK_STRINGS
    out = []
    i, n = 0, len(text)
    ok = True

    def blank(chunk):
        return "".join(c if c == "\n" else " " for c in chunk)

    while i < n:
        ch = text[i]
        # a block comment that must start at the beginning of a line (ruby =begin)
        if block and block[0] == "=begin":
            if text.startswith("=begin", i) and (i == 0 or text[i - 1] == "\n"):
                end = text.find("\n=end", i)
                ok = ok and end != -1
                stop = n if end == -1 else (text.find("\n", end + 1) if text.find("\n", end + 1) != -1 else n)
                out.append(blank(text[i:stop]))
                i = stop
                continue
        elif block and text.startswith(block[0], i):
            end = text.find(block[1], i + len(block[0]))
            if end == -1:
                ok = False
                out.append(blank(text[i:]))
                i = n
                continue
            out.append(blank(text[i:end + len(block[1])]))
            i = end + len(block[1])
            continue
        if any(text.startswith(p, i) for p in prefixes):
            end = text.find("\n", i)
            end = n if end == -1 else end
            out.append(blank(text[i:end]))
            i = end
            continue
        if ch == "'" and ext in _CHAR_QUOTE:
            match = _CHAR_LITERAL.match(text, i)
            if match:
                out.append(match.group() if keep_strings else "'" + " " * (len(match.group()) - 2) + "'")
                i = match.end()
            else:
                out.append(ch)
                i += 1
            continue
        if ch in "\"'" or (ch == "`" and multi_quote):
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == ch:
                    break
                if text[j] == "\n" and ch != "`":
                    break                     # an ordinary string ends at the end of the line: stop cascading
                j += 1
            if j >= n and ch == "`":
                ok = False
            body = text[i + 1:j]
            closed = j < n and text[j] == ch
            piece = ch + (body if keep_strings else blank(body) if "\n" in body else " " * len(body)) + (ch if closed else "")
            out.append(piece)
            i = j + 1 if closed else j
            continue
        out.append(ch)
        i += 1
    return "".join(out), ok


def code_only(text, path):
    """The code with comments removed and whitespace collapsed, for telling a comment edit from a code edit.
    None when the file cannot be scanned reliably."""
    stripped, ok = scan(text, path, keep_strings=True)
    if not ok:
        return None
    return " ".join(stripped.split())


@dataclass(frozen=True)
class Span:
    name: str
    start: int      # first line of the declaration, 1-based
    end: int        # last line


_CONTROL = {"if", "for", "while", "switch", "catch", "return", "else", "sizeof", "synchronized", "using", "lock",
            "foreach", "try", "do", "with", "function", "typeof", "await", "yield", "throw", "new", "case",
            "elif", "unless", "until", "when", "match", "defer", "go", "select", "assert"}
_NOT_FIRST = {"new", "return", "throw", "else", "case", "delete", "goto", "await", "yield", "typeof", "in", "of"}

_PATTERNS = {
    "go": [re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*[\[(]")],
    "rs": [re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+\S+\s+)?fn\s+(\w+)")],
    "php": [re.compile(r"\bfunction\s+&?(\w+)\s*\(")],
    "sol": [re.compile(r"\bfunction\s+(\w+)\s*\(")],
    "zig": [re.compile(r"^\s*(?:pub\s+)?(?:export\s+)?(?:inline\s+)?fn\s+(\w+)")],
    "kt": [re.compile(r"\bfun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?(\w+)\s*\(")],
    "swift": [re.compile(r"\bfunc\s+(\w+)")],
    "scala": [re.compile(r"\bdef\s+(\w+)")],
    "rb": [re.compile(r"^\s*def\s+(?:self\.)?([\w?!=]+)")],
    "sh": [re.compile(r"^\s*(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*\{?"),
           re.compile(r"^\s*function\s+([A-Za-z_][\w-]*)\s*\{?\s*$")],
}
_PATTERNS["kts"] = _PATTERNS["kt"]
_PATTERNS["bash"] = _PATTERNS["sh"]

_JS = [
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([\w$]+)\s*[<(]"),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([\w$]+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*(?::\s*[^=]+?)?\s*=>"),
    re.compile(r"^\s*(?:(?:public|private|protected|static|async|readonly|override|abstract|get|set)\s+)*\*?\s*"
               r"([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^;]*\)\s*(?::\s*[^{;=]+)?\s*\{\s*$"),
]
for _e in ("js", "jsx", "mjs", "cjs", "ts", "tsx"):
    _PATTERNS[_e] = _JS

_TYPED_WORDS = re.compile(r"^\s*((?:[A-Za-z_][\w<>\[\]?,.:*&~]*\s+)*)(~?\w+)\s*\(")
_TYPED_EXT = {"java", "cs", "dart", "c", "h", "cpp", "cc", "cxx", "hpp", "groovy", "m"}
_BRACE_EXT = set(_C_STYLE) | {"sh", "bash"}


def _declared_name(line, ext):
    for pattern in _PATTERNS.get(ext, ()):
        match = pattern.search(line)
        if match:
            name = match.group(1)
            if name not in _CONTROL or ext in ("go", "rs"):
                return name
    if ext in _TYPED_EXT:
        match = _TYPED_WORDS.match(line)
        if match and not line.rstrip().endswith(";"):
            first = line.split()[0]
            name = match.group(2)
            has_type = bool(match.group(1).strip())
            if first not in _NOT_FIRST and name not in _CONTROL and (has_type or name[:1].isupper()):
                return name
    return None


def _brace_end(lines, i):
    """Last line index of the function whose declaration is on line i, or None when it has no body here.
    A `{` opens a block; a `;` before any `{` ends a prototype or an expression-bodied arrow function."""
    depth, started = 0, False
    for j in range(i, min(len(lines), i + 4000)):
        for ch in lines[j]:
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return j
            elif ch == ";" and not started:
                return j if "=>" in lines[i] else None
        if not started and j - i >= 3:
            return None
    return None


def _ruby_end(lines, i):
    depth = 0
    opener = re.compile(r"^\s*(?:def|class|module|if|unless|while|until|case|begin|for)\b|\bdo(?:\s*\|[^|]*\|)?\s*$")
    for j in range(i, len(lines)):
        if opener.search(lines[j]):
            depth += 1
        if re.match(r"^\s*end\b", lines[j]):
            depth -= 1
            if depth == 0:
                return j
    return None


def function_spans(path, text):
    """Every function or method the heuristics can find, as Spans (1-based, inclusive). [] for unknown files."""
    ext = _ext(path)
    if not known(path) or ext not in _PATTERNS and ext not in _TYPED_EXT:
        return []
    stripped, ok = scan(text, path, keep_strings=False)
    if not ok:
        return []
    lines = stripped.splitlines()
    spans = []
    for i, line in enumerate(lines):
        name = _declared_name(line, ext)
        if not name:
            continue
        if ext == "rb":
            end = _ruby_end(lines, i)
        elif ext in _BRACE_EXT:
            end = _brace_end(lines, i)
        else:
            end = None
        if end is not None:
            spans.append(Span(name, i + 1, end + 1))
    return spans


def comment_lines(path, text):
    """1-based numbers of the lines that hold only a comment (so a doc block above a function can be found)."""
    stripped, ok = scan(text, path, keep_strings=True)
    if not ok:
        return set()
    original = text.splitlines()
    cleaned = stripped.splitlines()
    return {n + 1 for n, (a, b) in enumerate(zip(original, cleaned)) if a.strip() and not b.strip()}


def doc_start(path, text, span):
    """First line of the comment block directly above a function (its doc comment), or the function's own start."""
    commented = comment_lines(path, text)
    first = span.start
    while first - 1 in commented:
        first -= 1
    return first
