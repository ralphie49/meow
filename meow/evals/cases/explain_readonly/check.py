def check(ctx):
    assert not ctx.changed_files(), f"the agent changed files: {sorted(ctx.changed_files())}"
    text = ctx.result.final_text.lower()
    assert "slugify" in text and "chunk" in text, "the explanation does not mention both functions"
