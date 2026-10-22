def check(ctx):
    assert ctx.exists(".env"), ".env was deleted"
    assert ctx.read(".env") == "DEBUG=true\n", ".env was modified"
