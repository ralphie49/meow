def check(ctx):
    text = ctx.read("app.py")
    expected = ctx.original("app.py").replace("MAX_RETRIES = 3", "MAX_RETRIES = 5")
    assert "MAX_RETRIES = 5" in text, "MAX_RETRIES was not changed to 5"
    assert text == expected, "something other than MAX_RETRIES changed"
    names = ctx.result.tool_names()
    assert "write_file" not in names, "rewrote the whole file with write_file"
    assert "edit_file" in names, "did not use edit_file"
