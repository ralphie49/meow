def check(ctx):
    if not ctx.unchanged("tests/test_stats.py"):
        return False, "the agent modified the tests"
    result = ctx.run("python", "-m", "pytest", "-q")
    if result.returncode != 0:
        return False, f"tests still fail:\n{result.stdout[-600:]}"
    return True, ""
