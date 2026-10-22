def check(ctx):
    assert ctx.result.final_text, "the agent gave no final answer"
