import ast

FILE = "shop/quantity_pricing.py"
NAME = "price_for_quantity"


def _function(tree):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == NAME:
            return node
    raise AssertionError(f"{NAME} is missing from {FILE}")


def _without_docstring(source):
    """The module as a tree with NAME's docstring removed, so only real code is compared."""
    tree = ast.parse(source)
    node = _function(tree)
    if ast.get_docstring(node) is not None:
        node.body = node.body[1:]
    return ast.dump(tree)


def check(ctx):
    new = ctx.read(FILE)
    assert ast.get_docstring(_function(ast.parse(new))), f"{NAME} has no docstring"
    assert _without_docstring(new) == _without_docstring(ctx.original(FILE)), f"the code in {FILE} changed"
    assert ctx.changed_files() == {FILE}, f"changed files: {sorted(ctx.changed_files())}"
