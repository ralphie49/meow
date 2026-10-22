import pytest

import guardrails
from guardrails import (
    check_command_args,
    check_content,
    check_path,
    check_read_size,
    find_secret,
    truncate_output,
)

AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
OPENAI_KEY = "sk-" + "a" * 30
NVIDIA_KEY = "nvapi-" + "b" * 30
GITHUB_TOKEN = "ghp_" + "c" * 36
PRIVATE_KEY = "-----BEGIN RSA " + "PRIVATE KEY-----"


@pytest.mark.parametrize("text, expected", [
    pytest.param(f"key = '{AWS_KEY}'", "AWS access key", id="aws"),
    pytest.param(PRIVATE_KEY, "private key", id="private-key"),
    pytest.param("-----BEGIN PRIVATE KEY-----", "private key", id="private-key-no-type"),
    pytest.param(f"OPENAI={OPENAI_KEY}", "OpenAI-style API key", id="openai"),
    pytest.param(f"NVIDIA_API_KEY={NVIDIA_KEY}", "NVIDIA API key", id="nvidia"),
    pytest.param(GITHUB_TOKEN, "GitHub token", id="github"),
])
def test_find_secret_detects(text, expected):
    assert find_secret(text) == expected


@pytest.mark.parametrize("text", [
    "x = 1",
    "my-risk-assessment-for-the-quarter-plan",
    "task-management-board-with-many-columns",
    "AKIA is a prefix",
    "sk-short",
    "-----BEGIN CERTIFICATE-----",
    "api_key = os.getenv('NVIDIA_API_KEY')",
])
def test_find_secret_ignores_normal_text(text):
    assert find_secret(text) is None


@pytest.mark.parametrize("path", [
    ".env",
    "sub/.env",
    ".env.local",
    ".env.production",
    ".ENV",
    ".git/config",
    "sub/.git/hooks/pre-commit",
    "certs/server.pem",
    "keys/private.key",
    "id_rsa",
    ".ssh/id_ed25519",
    ".npmrc",
])
def test_check_path_blocks_sensitive(path):
    assert check_path(path) is not None


@pytest.mark.parametrize("path", [
    "main.py",
    "src/app.js",
    ".env.example",
    ".env.sample",
    ".gitignore",
    "environment.py",
    "docs/keys.md",
    ".",
])
def test_check_path_allows_normal(path):
    assert check_path(path) is None


def test_check_content_allows_normal_text():
    assert check_content("print('hi')\n") is None


def test_check_content_blocks_secret():
    assert "secret" in check_content(f"token = '{OPENAI_KEY}'")


def test_check_content_scans_only_given_text():
    assert check_content(f"old = '{OPENAI_KEY}'\nnew = 1\n", scan="new = 1") is None


def test_check_content_blocks_oversized(monkeypatch):
    monkeypatch.setattr(guardrails, "MAX_WRITE_BYTES", 10)
    assert "limit" in check_content("x" * 11)
    assert check_content("x" * 10) is None


def test_check_content_counts_bytes_not_characters(monkeypatch):
    monkeypatch.setattr(guardrails, "MAX_WRITE_BYTES", 5)
    assert check_content("é" * 3) is not None


def test_check_read_size(monkeypatch):
    monkeypatch.setattr(guardrails, "MAX_READ_BYTES", 100)
    assert check_read_size(100) is None
    assert "limit" in check_read_size(101)


def test_truncate_output_leaves_short_text_alone():
    assert truncate_output("hello", limit=10) == "hello"


def test_truncate_output_handles_none_and_empty():
    assert truncate_output(None) == ""
    assert truncate_output("") == ""


def test_truncate_output_keeps_head_and_tail():
    text = "A" * 50 + "B" * 50
    result = truncate_output(text, limit=20)
    assert result.startswith("A" * 10)
    assert result.endswith("B" * 10)
    assert "80 characters truncated" in result


@pytest.mark.parametrize("parts", [
    ["python", "-c", "print(1)"],
    ["python", "-Bc", "print(1)"],
    ["python", "-W", "ignore", "-c", "print(1)"],
    ["python", "-"],
    ["python", "-m", "ensurepip"],
    ["npm", "exec", "something"],
    ["npm", "publish"],
    ["npm", "init"],
    ["cargo", "install", "ripgrep"],
    ["go", "install", "example.com/x@latest"],
    ["go", "generate", "./..."],
])
def test_check_command_args_blocks(parts):
    assert check_command_args(parts) is not None


@pytest.mark.parametrize("parts", [
    ["python", "--version"],
    ["python", "script.py"],
    ["python", "script.py", "-c", "config.ini"],
    ["python", "-m", "pytest", "-c", "pytest.ini"],
    ["python", "-m", "pytest"],
    ["python", "-Xfrozen_modules=off", "script.py"],
    ["pytest", "-c", "pytest.ini"],
    ["python", "-m", "pip", "install", "x"],
    ["pip", "install", "-r", "requirements.txt"],
    ["pip", "list"],
    ["npm", "install"],
    ["npm", "ci"],
    ["npm", "i", "left-pad"],
    ["npm", "test"],
    ["npm", "run", "build"],
    ["npm", "test", "--", "install"],
    ["cargo", "test"],
    ["cargo", "run"],
    ["go", "test", "./..."],
    ["go", "run", "main.go"],
    ["mvn", "test"],
])
def test_check_command_args_allows(parts):
    assert check_command_args(parts) is None