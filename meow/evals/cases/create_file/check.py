import ast


def check(ctx):
    assert ctx.exists("greet.py"), "greet.py was not created"
    tree = ast.parse(ctx.read("greet.py"))
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "greet"]
    assert funcs, "no function named greet"
    assert len(funcs[0].args.args) == 1, "greet must take exactly one argument"
    assert "Hello, " in ctx.read("greet.py"), "greeting text is missing"
