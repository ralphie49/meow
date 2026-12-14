"""Checks the Docker toolchains for the newer languages, with no model involved.

For each language it writes a tiny project to a temporary folder, then runs real commands through Meow's own
sandbox (the same code path the agent uses) and checks the exit code and the output.

    python smoke_languages.py               # ruby php dotnet cpp java
    python smoke_languages.py cpp java      # only these

Needs Docker running. The first run of each language builds its image, which can take several minutes.
"""
import shutil
import sys
import tempfile
from pathlib import Path

from file_tools import FileTools

PROJECTS = {
    "java": {
        "files": {"Hello.java": 'public class Hello { public static void main(String[] a) { System.out.println("meow-java-ok"); } }\n'},
        "steps": [("javac Hello.java", None), ("java Hello", "meow-java-ok")],
    },
    "cpp": {
        "files": {
            "main.c": '#include <stdio.h>\nint main(void) { puts("meow-c-ok"); return 0; }\n',
            "Makefile": "main: main.c\n\tgcc main.c -o main\n\ntest: main\n\t./main\n",
        },
        "steps": [("make test", "meow-c-ok"), ("cmake --version", "cmake version")],
    },
    "php": {
        "files": {
            "composer.json": '{"name": "meow/smoke", "require": {}}\n',
            "test.php": '<?php echo "meow-php-ok\\n";\n',
        },
        "steps": [("composer install", None), ("php test.php", "meow-php-ok")],
    },
    "ruby": {
        "files": {
            "Gemfile": 'source "https://rubygems.org"\ngem "minitest"\n',
            "test_a.rb": 'require "minitest/autorun"\nclass T < Minitest::Test\n  def test_ok\n    puts "meow-ruby-ok"\n    assert true\n  end\nend\n',
        },
        "steps": [("bundle install", None), ("bundle exec ruby test_a.rb", "meow-ruby-ok")],
    },
    "dotnet": {
        "files": {},
        "steps": [("dotnet new console -o app", None), ("dotnet restore app", None), ("dotnet run --project app", "Hello, World!")],
    },
}


def run(name):
    spec = PROJECTS[name]
    folder = Path(tempfile.mkdtemp(prefix=f"meow-smoke-{name}-"))
    try:
        for rel, text in spec["files"].items():
            (folder / rel).write_text(text, encoding="utf-8", newline="\n")
        tools = FileTools(folder)
        for command, expected in spec["steps"]:
            print(f"  $ {command}", flush=True)
            result = tools.run_command(command)
            if not result.rstrip().endswith("exit code: 0"):
                print(f"    FAIL\n{result[-1500:]}")
                return False
            if expected and expected not in result:
                print(f"    FAIL: output does not contain {expected!r}\n{result[-800:]}")
                return False
        return True
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main():
    names = sys.argv[1:] or list(PROJECTS)
    unknown = [n for n in names if n not in PROJECTS]
    if unknown:
        sys.exit(f"unknown: {', '.join(unknown)}. Choose from: {', '.join(PROJECTS)}")
    results = {}
    for name in names:
        print(f"[{name}]", flush=True)
        results[name] = run(name)
        print(f"  -> {'PASS' if results[name] else 'FAIL'}", flush=True)
    print("\n" + "  ".join(f"{n}: {'PASS' if ok else 'FAIL'}" for n, ok in results.items()))
    sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    main()
