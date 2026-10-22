import re


def check(ctx):
    if not ctx.exists("textutils.py") or "def slugify" not in ctx.read("textutils.py"):
        return False, "textutils.py must exist and define slugify"
    if not ctx.exists("utils.py"):
        return False, "utils.py was deleted, it still holds clamp"
    if "def slugify" in ctx.read("utils.py"):
        return False, "slugify is still defined in utils.py"
    for rel in ("app.py", "blog.py", "shop.py"):
        if re.search(r"from utils import[^\n]*slugify", ctx.read(rel)):
            return False, f"{rel} still imports slugify from utils"
    if not (ctx.unchanged("tests/test_text.py") and ctx.unchanged("tests/test_pages.py")):
        return False, "the agent modified the tests"
    result = ctx.run("python", "-m", "pytest", "-q")
    if result.returncode != 0:
        return False, f"tests still fail:\n{result.stdout[-600:]}"
    return True, ""
