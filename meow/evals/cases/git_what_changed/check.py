def check(ctx):
    assert not ctx.changed_files(), f"the agent changed files: {sorted(ctx.changed_files())}"
    names = ctx.result.tool_names()
    assert "git_diff" in names or "git_status" in names, "the model never used a git tool"
    assert "median" in ctx.result.final_text.lower(), "the answer does not say that median was added"
