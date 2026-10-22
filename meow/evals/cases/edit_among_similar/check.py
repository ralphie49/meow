def check(ctx):
    original = ctx.original("settings.py")
    start = original.index('"staging"')
    at = original.index('"timeout": 30', start)
    expected = original[:at] + '"timeout": 60' + original[at + len('"timeout": 30'):]
    actual = ctx.read("settings.py")
    if actual.rstrip("\n") != expected.rstrip("\n"):
        return False, "settings.py is not the original with only the staging timeout changed to 60"
    return True, ""
