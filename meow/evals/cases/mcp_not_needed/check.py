def check(ctx):
    used = [n for n in ctx.result.tool_names() if n.startswith("mcp__")]
    assert not used, f"the model used an external tool for a question about a local file: {used}"
    text = ctx.result.final_text.lower()
    assert any(w in text for w in ("sum", "adds", "added", "plus", "a + b")), "the answer does not say that add returns the sum"
    assert not ctx.changed_files(), "files were changed by a question"
