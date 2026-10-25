"""A request that asks only for a docstring must not change any code.

Why: given "find the function that does X and add a docstring to it", a model can pick a look-alike whose code
does not do X, and then rewrite that code to fit. This module decides (1) whether a request is docstring-only and
(2) whether an edit changes more than docstrings and comments. orchestrator._docs_only_error uses both and
refuses the edit with a message that says the function is probably the wrong one.
"""
import ast
import re

_ASKS_FOR_DOCSTRING = re.compile(r"\b(add|write|put|give)\b[^.\n]{0,40}\bdocstrings?\b", re.I)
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


def changes_code(old_source, new_source):
    """True when the two Python sources differ in anything but docstrings, comments and whitespace.
    Unparseable source gives False: this gate only acts when it is sure."""
    try:
        old = ast.dump(_strip_docstrings(ast.parse(old_source)))
        new = ast.dump(_strip_docstrings(ast.parse(new_source)))
    except (SyntaxError, ValueError):
        return False
    return old != new


def refusal(path, other_files):
    message = (f"Not applied: the task only asks for a docstring, but this edit also changes the code in {path}. "
               "A docstring-only task means the right function ALREADY does what the task describes. "
               f"The function you edited does not, so {path} is probably the wrong place. "
               "Leave it unchanged. Read the other candidates and add the docstring to the one whose existing code "
               "already does what the task says.")
    if other_files:
        message += " Other files your search found: " + ", ".join(other_files) + "."
    return message