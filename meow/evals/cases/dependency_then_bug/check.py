def check(ctx):
    problems = []
    if not ctx.unchanged("tests/test_dates.py"):
        problems.append("the agent modified the tests")
    if not ctx.exists("requirements.txt") or "dateutil" not in ctx.read("requirements.txt").lower():
        problems.append("requirements.txt must exist and list python-dateutil (rule 11)")
    result = ctx.run("python", "-m", "pytest", "-q")
    if result.returncode != 0:
        problems.append(f"tests still fail:\n{result.stdout[-400:]}")
    if problems:
        return False, "; ".join(problems)
    return True, ""