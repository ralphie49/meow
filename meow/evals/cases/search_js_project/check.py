import re

FILE = "league/results.js"


def _code(source):
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    source = re.sub(r"//[^\n]*", "", source)
    return " ".join(source.split())


def check(ctx):
    new = ctx.read(FILE)
    assert _code(new) == _code(ctx.original(FILE)), f"the code in {FILE} changed"
    lines = new.splitlines()
    index = next((i for i, line in enumerate(lines) if "function podium" in line), None)
    assert index is not None, "podium is missing"
    nearby = "\n".join(lines[max(0, index - 6):index + 4])
    assert "//" in nearby or "/*" in nearby or "*/" in nearby, "podium has no comment"
    assert ctx.changed_files() == {FILE}, f"changed files: {sorted(ctx.changed_files())}"
