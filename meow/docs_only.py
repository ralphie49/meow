"""A request that asks only for a docstring (or a doc comment) must not change any code.

Python is checked with the `ast` module. Other languages (see languages.py) are checked by removing comments:
a change that only touches comments and whitespace is a documentation edit.

Why: given "find the function that does X and add a docstring to it", a model can pick a look-alike whose code
does not do X, and then rewrite that code to fit. This module decides (1) whether a request is docstring-only and
(2) whether an edit changes more than docstrings and comments. orchestrator._docs_only_error uses both and
refuses the edit with a message that says the function is probably the wrong one.
"""
import ast
import copy
import difflib
import re

import languages

_ASKS_FOR_DOCSTRING = re.compile(
    r"\b(add|write|put|give)\b[^.\n]{0,40}\b(docstrings?|doc[ -]?comments?|jsdoc|javadoc|godoc|rustdoc|doxygen|"
    r"documentation comments?)\b", re.I)
_ASKS_FOR_MORE = re.compile(
    r"\b(fix|implement|refactor|rename|rewrite|remove|delete|replace|create|move|bug|feature|optimi[sz]e|"
    r"test|tests|handle|support)\b", re.I)


def is_docs_only_request(text):
    text = text or ""
    return bool(_ASKS_FOR_DOCSTRING.search(text)) and not _ASKS_FOR_MORE.search(text)


def _strip_docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:] or [ast.Pass()]
    return tree


def applies_to(path):
    """The gate works on Python files and on every language languages.py can scan."""
    return str(path).endswith(".py") or languages.known(path)


def changes_code(old_source, new_source, path="x.py"):
    """True when the two sources differ in anything but docstrings, comments and whitespace.
    Source that cannot be read reliably gives False: this gate only acts when it is sure."""
    if not str(path).endswith(".py"):
        old_code, new_code = languages.code_only(old_source, path), languages.code_only(new_source, path)
        return old_code is not None and new_code is not None and old_code != new_code
    try:
        old = ast.dump(_strip_docstrings(ast.parse(old_source)))
        new = ast.dump(_strip_docstrings(ast.parse(new_source)))
    except (SyntaxError, ValueError):
        return False
    return old != new


_PLACEHOLDER_WORDS = re.compile(r"\b(TODO|FIXME|XXX|placeholder|not implemented|unimplemented)\b", re.I)


def _docstring(node):
    body = node.body
    if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        return body[0].value.value
    return None


def _is_trivial(stmt):
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):    # ... or a bare string
        return True
    if isinstance(stmt, ast.Return):
        return stmt.value is None or isinstance(stmt.value, ast.Constant)
    if isinstance(stmt, ast.Raise):
        target = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
        return isinstance(target, ast.Name) and target.id == "NotImplementedError"
    return False


def _is_stub(node, source):
    """An unfinished function: a body of only pass, ..., a constant return or NotImplementedError, and either that
    body is pass/.../NotImplementedError or the function is marked TODO, FIXME, placeholder and so on."""
    doc = _docstring(node)
    body = node.body[1:] if doc is not None else node.body
    if not body or not all(_is_trivial(stmt) for stmt in body):
        return False
    only_empty = all(isinstance(st, (ast.Pass, ast.Raise)) or isinstance(st, ast.Expr) for st in body)
    text = ast.get_source_segment(source, node) or ""
    if doc:
        text = text.replace(doc, "")
    return only_empty or bool(_PLACEHOLDER_WORDS.search(text))


_LITERAL = (r"""(?:"[^"]*"|'[^']*'|`[^`]*`|-?\d[\w.]*|true|false|null|nil|none|undefined|\[\s*\]|\{\s*\}|\(\s*\))""")
_RETURN_CONSTANT = re.compile(rf"^return\s*{_LITERAL}?\s*$", re.I)
_NOT_DONE = re.compile(r"^(?:throw|raise|panic|die|abort|fail)\b.*(?:not\s*implemented|unimplemented|todo)", re.I)
_MACRO_STUB = re.compile(r"^(?:todo|unimplemented)!?\s*\(", re.I)


def _changed_lines(old_source, new_source):
    old_lines, new_lines = old_source.splitlines(), new_source.splitlines()
    changed = set()
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            changed.update(range(j1 + 1, j2 + 1))
    return changed


def _language_stub_body(path, source, span):
    """True when a function in a non-Python language has only a placeholder body."""
    code, ok = languages.scan(source, path, keep_strings=True)
    if not ok:
        return False
    lines = code.splitlines()[span.start - 1:span.end]
    original = "\n".join(source.splitlines()[span.start - 1:span.end])
    block = "\n".join(lines)
    if path.endswith(".rb"):
        body = "\n".join(lines[1:-1])
    elif "{" in block and "}" in block:
        body = block[block.index("{") + 1:block.rindex("}")]
    else:
        return False                                  # an expression-bodied function is real code
    statements = [part.strip() for part in re.split(r"[;\n]", body) if part.strip()]
    if not statements:
        return True                                   # an empty body
    marked = bool(_PLACEHOLDER_WORDS.search(original))
    for statement in statements:
        if _NOT_DONE.match(statement) or _MACRO_STUB.match(statement):
            continue
        if marked and (_RETURN_CONSTANT.match(statement) or statement.lower() in ("pass", "nil", "none", ":")):
            continue
        return False
    return True


def _function_code(path, source, span):
    code, _ = languages.scan(source, path, keep_strings=True)
    return " ".join(" ".join(code.splitlines()[span.start - 1:span.end]).split())


def _language_stub(old_source, new_source, path):
    """A placeholder counts if it was one before the edit too: deleting its TODO comment must not hide it."""
    changed = _changed_lines(old_source, new_source)
    if not changed:
        return None
    old_stubs = {(span.name, _function_code(path, old_source, span))
                 for span in languages.function_spans(path, old_source)
                 if _language_stub_body(path, old_source, span)}
    for span in languages.function_spans(path, new_source):
        first = languages.doc_start(path, new_source, span)
        if not any(first <= number <= span.end for number in changed):
            continue
        if (_language_stub_body(path, new_source, span)
                or (span.name, _function_code(path, new_source, span)) in old_stubs):
            return span.name
    return None


def _code_dump(node):
    """The function's code with its docstring left out, to recognise the same function before and after an edit."""
    return ast.dump(_strip_docstrings(copy.deepcopy(node)))


def stub_with_new_docstring(old_source, new_source, path="x.py"):
    """Name of an unfinished function that this edit documents (a new docstring or doc comment), else None."""
    if not str(path).endswith(".py"):
        return _language_stub(old_source, new_source, path)
    try:
        old_tree, new_tree = ast.parse(old_source), ast.parse(new_source)
    except (SyntaxError, ValueError):
        return None
    old_docs, old_stubs = {}, set()
    for node in ast.walk(old_tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            old_docs.setdefault(node.name, set()).add(_docstring(node))
            if _is_stub(node, old_source):
                old_stubs.add((node.name, _code_dump(node)))
    for node in ast.walk(new_tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = _docstring(node)
            if doc is None or doc in old_docs.get(node.name, set()):
                continue
            # a placeholder before the edit still counts when the edit deleted its TODO comment
            if _is_stub(node, new_source) or (node.name, _code_dump(node)) in old_stubs:
                return node.name
    return None


def stub_refusal(path, name, other_files):
    message = (f"Not applied: {name} in {path} is an unfinished placeholder (its body is only a stub). "
               "A docstring-only task means the right function ALREADY does what the task describes, "
               f"so {name} cannot be it. Leave it unchanged. Read the other candidates and add the docstring to "
               "the one whose existing code really does what the task says.")
    if other_files:
        message += " Other files your search found: " + ", ".join(other_files) + "."
    return message


def refusal(path, other_files):
    message = (f"Not applied: the task only asks for a docstring, but this edit also changes the code in {path}. "
               "A docstring-only task means the right function ALREADY does what the task describes. "
               f"The function you edited does not, so {path} is probably the wrong place. "
               "Leave it unchanged. Read the other candidates and add the docstring to the one whose existing code "
               "already does what the task says.")
    if other_files:
        message += " Other files your search found: " + ", ".join(other_files) + "."
    return message