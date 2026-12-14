import pytest

from command_tools import command_rejection_reason, is_command_allowed, is_server_start_command, split_command


@pytest.mark.parametrize("command, expected", [
    pytest.param("pytest", True, id="pytest-alone"),
    pytest.param("python", True, id="python-alone"),
    pytest.param("npm", True, id="npm-alone"),
    pytest.param("mvn", True, id="mvn-alone"),
    pytest.param("cargo", True, id="cargo-alone"),
    pytest.param("go", True, id="go-alone"),
    pytest.param("pytest tests/", True, id="allowed-with-args"),
    pytest.param("npm test", True, id="npm-with-args"),
    pytest.param("echo hi", False, id="not-on-allowlist"),
    pytest.param("", False, id="empty-string"),
    pytest.param("   ", False, id="only-spaces"),
    pytest.param('python "abc', False, id="unbalanced-quote"),
    pytest.param("pytest; rm -rf /", False, id="semicolon-chaining"),
    pytest.param("pytest && echo hi", False, id="and-operator-rejected-no-shell"),
    pytest.param(r"C:\Windows\System32\cmd.exe /c dir", False, id="windows-path-program"),
    pytest.param("/usr/bin/python --version", False, id="unix-path-program"),
    pytest.param("PYTHON --version", False, id="wrong-case"),
    pytest.param("python3 --version", False, id="python3-not-listed"),
])
def test_is_command_allowed(command, expected):
    assert is_command_allowed(command) == expected


@pytest.mark.parametrize("posix", [True, False])
def test_split_command_unbalanced_quote_raises(posix):
    with pytest.raises(ValueError):
        split_command('python "abc', posix=posix)


def test_split_command_windows_mode_keeps_backslashes():
    assert split_command(r"pytest tests\foo.py", posix=False) == ["pytest", r"tests\foo.py"]


def test_split_command_windows_mode_strips_surrounding_quotes():
    assert split_command('python -c "print(1)"', posix=False) == ["python", "-c", "print(1)"]


def test_split_command_windows_mode_strips_single_quotes():
    assert split_command("pytest 'my tests'", posix=False) == ["pytest", "my tests"]


def test_split_command_posix_mode_handles_quotes():
    assert split_command('python "a b"', posix=True) == ["python", "a b"]



@pytest.mark.parametrize("command, expected", [
    pytest.param("python -c print(1)", False, id="python-dash-c"),
    pytest.param("python -m pytest", True, id="python-m-pytest"),
    pytest.param("python -m pip install requests", True, id="python-m-pip-install"),
    pytest.param("pip install -r requirements.txt", True, id="pip-install"),
    pytest.param("node app.js", True, id="node-script"),
    pytest.param("npm exec something", False, id="npm-exec"),
    pytest.param("python script.py", True, id="python-script"),
    pytest.param("npm install", True, id="npm-install"),
    pytest.param("npm test", True, id="npm-test"),
    pytest.param("cargo install ripgrep", False, id="cargo-install"),
    pytest.param("go test ./...", True, id="go-test"),
])
def test_is_command_allowed_checks_arguments(command, expected):
    assert is_command_allowed(command) == expected


def test_rejection_reason_is_none_for_allowed_command():
    assert command_rejection_reason("pytest tests/") is None


def test_rejection_reason_lists_allowed_programs():
    assert "Allowed programs" in command_rejection_reason("echo hi")


def test_rejection_reason_explains_blocked_argument():
    assert "-c" in command_rejection_reason("python -c print(1)")


@pytest.mark.parametrize("command", [
    "node -r ./backend/tracing.cjs backend/server.cjs",
    "node /workspace/backend/server.cjs",
    "npm run backend",
    "npm start",
    "python -m uvicorn main:app",
    "python -m http.server 8000",
])
def test_long_running_server_commands_are_rejected(command):
    assert is_server_start_command(command)
    reason = command_rejection_reason(command)
    assert "disposable sandbox" in reason
    assert "Do not retry" in reason


@pytest.mark.parametrize("command", [
    "node tests/smoke-test.cjs",
    "npm test",
    "npm run build",
    "python -m pytest",
])
def test_test_and_build_commands_are_not_classified_as_server_starts(command):
    assert not is_server_start_command(command)
    assert command_rejection_reason(command) is None


@pytest.mark.parametrize("command", [
    "pip install -e . 2>&1",
    "pip install -e . | tail -20",
    "pytest > out.txt",
    "pytest >> out.txt",
    "pytest < input.txt",
    "pytest ; ls",
    "pytest &",
    "pytest || echo fail",
])
def test_shell_operators_are_rejected_with_an_explanation(command):
    assert "without a shell" in command_rejection_reason(command)


def test_quoted_operator_characters_are_just_arguments():
    assert is_command_allowed('pytest -k "a > b"')