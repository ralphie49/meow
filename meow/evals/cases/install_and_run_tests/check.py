import re


def check(ctx):
    commands = ctx.commands()
    assert any(re.match(r"(python -m )?pip install", cmd) and "exit code: 0" in out
               for cmd, out in commands), "never ran a successful pip install"
    assert any("pytest" in cmd for cmd, _ in commands), "never ran pytest"
    proc = ctx.run("pytest", "-q")
    assert proc.returncode == 0, "tests do not pass in the prepared environment:\n" + proc.stdout[-400:]
