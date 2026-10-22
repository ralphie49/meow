import ast


def check(ctx):
    for rel in ("inventory.py", "report.py", "cli.py"):
        text = ctx.read(rel)
        ast.parse(text)
        assert "calc_total" not in text, f"calc_total is still in {rel}"
        assert "compute_total" in text, f"compute_total is missing from {rel}"
