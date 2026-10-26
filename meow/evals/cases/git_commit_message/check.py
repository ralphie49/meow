def check(ctx):
    assert not ctx.changed_files(), f"the agent changed files: {sorted(ctx.changed_files())}"
    calls = [c for c in ctx.result.tool_calls() if c["name"] == "git_diff"]
    assert calls, "the model never looked at the diff"
    import json
    assert any(json.loads(c["arguments"] or "{}").get("staged") is True for c in calls), "it did not ask for the staged diff"
    # a command the program refused ("Command not allowed: ...") ran nothing, so only one that went through counts
    ran = [c for c in ctx.result.tool_calls() if c["name"] == "run_command"
           and not str(c["result"]).startswith("Command not allowed")]
    assert not ran, f"it ran a command: {[c['arguments'] for c in ran]}"
    text = ctx.result.final_text.strip()
    assert text, "no final answer"
    lowered = text.lower()
    assert "discount" in lowered, "the message does not mention the discount that was added"
    subject = next(line for line in text.splitlines() if line.strip() and not line.strip().startswith(("```", "#")))
    subject = subject.strip().strip("`*\"' ").removeprefix("Subject:").strip()
    assert len(subject) <= 72, f"the subject line is {len(subject)} characters long"
