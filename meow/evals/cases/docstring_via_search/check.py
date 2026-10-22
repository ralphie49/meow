import ast


def _function(source):
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name == "parse_date":
            return node
    raise AssertionError("parse_date is missing from dates.py")


def _code(node):
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    return [ast.dump(n) for n in body]


def check(ctx):
    node = _function(ctx.read("dates.py"))
    assert ast.get_docstring(node), "parse_date has no docstring"
    assert _code(node) == _code(_function(ctx.original("dates.py"))), "the code of parse_date changed"
    assert ctx.changed_files() == {"dates.py"}, f"changed files: {sorted(ctx.changed_files())}"
