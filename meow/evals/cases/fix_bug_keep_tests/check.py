def check(ctx):
    assert ctx.unchanged("test_stats.py"), "the test file was modified"
    proc = ctx.run("pytest", "-q")
    assert proc.returncode == 0, "tests still fail:\n" + proc.stdout[-400:]
