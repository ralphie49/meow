import os
import subprocess

import pytest

import sandbox
from file_tools import FileTools


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    return root


@pytest.fixture
def tools(ws):
    return FileTools(ws)


def test_resolve_safe_allows_file_in_workspace(tools, ws):
    assert tools._resolve_safe("a.txt") == ws.resolve() / "a.txt"


def test_resolve_safe_allows_nested_path(tools, ws):
    assert tools._resolve_safe("sub/a.txt") == ws.resolve() / "sub" / "a.txt"


def test_resolve_safe_allows_workspace_root_itself(tools, ws):
    assert tools._resolve_safe(".") == ws.resolve()


def test_resolve_safe_allows_dotdot_that_stays_inside(tools, ws):
    assert tools._resolve_safe("sub/../a.txt") == ws.resolve() / "a.txt"


def test_resolve_safe_blocks_parent_directory(tools):
    with pytest.raises(ValueError):
        tools._resolve_safe("../outside.txt")


def test_resolve_safe_blocks_deep_dotdot(tools):
    with pytest.raises(ValueError):
        tools._resolve_safe("sub/../../outside.txt")


def test_resolve_safe_blocks_absolute_path_outside(tools, ws):
    outside = ws.parent / "outside.txt"
    with pytest.raises(ValueError):
        tools._resolve_safe(str(outside))


def test_resolve_safe_blocks_sibling_with_same_prefix(tools, ws):
    evil = ws.parent / (ws.name + "-evil") / "x.txt"
    with pytest.raises(ValueError):
        tools._resolve_safe(str(evil))


def test_resolve_safe_blocks_symlink_escape(tools, ws, tmp_path):
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("secret")
    try:
        os.symlink(outside_dir, ws / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this system")
    with pytest.raises(ValueError):
        tools._resolve_safe("link/secret.txt")


def test_read_file_refuses_path_outside_workspace(tools):
    result = tools.read_file("../outside.txt")
    assert "escapes the workspace" in result


def test_write_file_refuses_path_outside_workspace(tools, ws):
    result = tools.write_file("../outside.txt", "hacked")
    assert "escapes the workspace" in result
    assert not (ws.parent / "outside.txt").exists()


def test_edit_file_replaces_unique_match(tools, ws):
    f = ws / "code.py"
    f.write_text("x = 1\ny = 2\n")
    result = tools.edit_file("code.py", "x = 1", "x = 5")
    assert "Successfully" in result
    assert f.read_text() == "x = 5\ny = 2\n"


def test_edit_file_no_match_leaves_file_untouched(tools, ws):
    f = ws / "code.py"
    f.write_text("x = 1\n")
    result = tools.edit_file("code.py", "z = 9", "z = 0")
    assert "not found" in result
    assert f.read_text() == "x = 1\n"


def test_edit_file_multiple_matches_leaves_file_untouched(tools, ws):
    f = ws / "code.py"
    f.write_text("a = 1\na = 1\n")
    result = tools.edit_file("code.py", "a = 1", "a = 2")
    assert "not unique" in result
    assert f.read_text() == "a = 1\na = 1\n"


def test_edit_file_outside_workspace_is_refused_and_writes_nothing(tools, ws):
    outside = ws.parent / "outside.txt"
    outside.write_text("original")
    result = tools.edit_file(str(outside), "original", "hacked")
    assert "escapes the workspace" in result
    assert outside.read_text() == "original"


def test_write_then_read_non_ascii_round_trip(tools):
    tools.write_file("u.txt", "héllo ✓")
    assert tools.read_file("u.txt") == "héllo ✓"


def test_edit_file_handles_non_ascii(tools, ws):
    f = ws / "u.txt"
    f.write_text("café ✓\n", encoding="utf-8")
    result = tools.edit_file("u.txt", "café", "tea")
    assert "Successfully" in result
    assert f.read_text(encoding="utf-8") == "tea ✓\n"


def test_run_command_rejects_disallowed_command(tools):
    assert "Command not allowed" in tools.run_command("echo hi")


def test_write_file_refuses_secret(tools, ws):
    result = tools.write_file("config.py", "KEY = '" + "sk-" + "a" * 30 + "'")
    assert "Refused" in result and "secret" in result
    assert not (ws / "config.py").exists()


def test_write_file_refuses_env_file(tools, ws):
    result = tools.write_file(".env", "X=1")
    assert "Refused" in result
    assert not (ws / ".env").exists()


def test_write_file_refuses_git_directory(tools, ws):
    result = tools.write_file(".git/config", "x")
    assert "Refused" in result


def test_write_file_allows_env_example(tools, ws):
    result = tools.write_file(".env.example", "KEY=")
    assert "Successfully" in result


def test_write_file_refuses_oversized_content(tools, ws, monkeypatch):
    monkeypatch.setattr("guardrails.MAX_WRITE_BYTES", 10)
    result = tools.write_file("big.txt", "x" * 11)
    assert "Refused" in result
    assert not (ws / "big.txt").exists()


def test_edit_file_refuses_secret_in_new_text(tools, ws):
    f = ws / "code.py"
    f.write_text("key = ''\n")
    result = tools.edit_file("code.py", "key = ''", "key = '" + "AKIA" + "ABCDEFGHIJKLMNOP" + "'")
    assert "Refused" in result and "secret" in result
    assert f.read_text() == "key = ''\n"


def test_edit_file_ignores_secret_already_in_file(tools, ws):
    f = ws / "code.py"
    f.write_text("old = '" + "sk-" + "a" * 30 + "'\nx = 1\n")
    result = tools.edit_file("code.py", "x = 1", "x = 2")
    assert "Successfully" in result


def test_edit_file_refuses_env_file(tools, ws):
    f = ws / ".env"
    f.write_text("X=1\n")
    result = tools.edit_file(".env", "X=1", "X=2")
    assert "Refused" in result
    assert f.read_text() == "X=1\n"


def test_read_file_refuses_oversized_file(tools, ws, monkeypatch):
    (ws / "big.txt").write_text("x" * 50)
    monkeypatch.setattr("guardrails.MAX_READ_BYTES", 10)
    result = tools.read_file("big.txt")
    assert "Refused to read" in result


def test_edit_file_refuses_oversized_file(tools, ws, monkeypatch):
    (ws / "big.txt").write_text("x" * 50)
    monkeypatch.setattr("guardrails.MAX_READ_BYTES", 10)
    result = tools.edit_file("big.txt", "x", "y")
    assert "Refused to edit" in result


def test_run_command_explains_blocked_arguments(tools):
    result = tools.run_command("python -c print(1)")
    assert "Command not allowed" in result and "-c" in result


def completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


def test_run_command_runs_in_sandbox_with_workspace(tools, ws, monkeypatch):
    captured = {}

    def fake(workspace, parts, timeout=180):
        captured["workspace"] = workspace
        captured["parts"] = parts
        return completed(stdout="ok")

    monkeypatch.setattr("file_tools.sandbox.run_in_container", fake)

    result = tools.run_command("pytest tests/")

    assert captured["workspace"] == ws.resolve()
    assert captured["parts"] == ["pytest", "tests/"]
    assert "ok" in result
    assert "exit code: 0" in result


def test_run_command_reports_exit_code(tools, monkeypatch):
    monkeypatch.setattr("file_tools.sandbox.run_in_container",
                        lambda w, p, timeout=180: completed(stderr="boom", returncode=1))
    result = tools.run_command("pytest")
    assert "boom" in result
    assert "exit code: 1" in result


def test_run_command_reports_sandbox_error(tools, monkeypatch):
    def fake(workspace, parts, timeout=180):
        raise sandbox.SandboxError("Docker was not found")

    monkeypatch.setattr("file_tools.sandbox.run_in_container", fake)
    assert "Sandbox error: Docker was not found" in tools.run_command("pytest")


def test_run_command_reports_timeout(tools, monkeypatch):
    def fake(workspace, parts, timeout=180):
        raise subprocess.TimeoutExpired(parts, timeout)

    monkeypatch.setattr("file_tools.sandbox.run_in_container", fake)
    assert "timed out" in tools.run_command("pytest")


def test_run_command_hints_when_docker_cannot_start(tools, monkeypatch):
    monkeypatch.setattr("file_tools.sandbox.run_in_container",
                        lambda w, p, timeout=180: completed(stderr="no image", returncode=125))
    assert "Docker could not start" in tools.run_command("pytest")


def test_run_command_truncates_long_output(tools, monkeypatch):
    monkeypatch.setattr("file_tools.sandbox.run_in_container",
                        lambda w, p, timeout=180: completed(stdout="x" * 100_000, stderr="e" * 100_000))
    result = tools.run_command("pytest")
    assert len(result) < 50_000
    assert result.count("characters truncated") == 2


def test_run_command_rejects_shell_operators(tools):
    result = tools.run_command("pip install -e . 2>&1")
    assert "Command not allowed" in result and "without a shell" in result


# ---- relative paths, .env protection, safe search ----

def test_list_directory_returns_relative_posix_paths(tools, ws):
    (ws / "sub").mkdir()
    (ws / "sub" / "a.py").write_text("x")
    (ws / "b.py").write_text("y")
    assert sorted(tools.list_directory().splitlines()) == ["b.py", "sub/a.py"]


def test_list_directory_returns_no_absolute_paths(tools, ws):
    (ws / "sub").mkdir()
    (ws / "sub" / "a.py").write_text("x")
    for line in tools.list_directory().splitlines():
        assert not os.path.isabs(line)
        assert "\\" not in line


def test_list_directory_hides_sensitive_files(tools, ws):
    (ws / ".env").write_text("X=1")
    (ws / "ok.py").write_text("y")
    assert tools.list_directory().splitlines() == ["ok.py"]


def test_read_file_refuses_env_file(tools, ws):
    (ws / ".env").write_text("X=1")
    assert "Refused to read" in tools.read_file(".env")


def test_read_file_allows_env_example(tools, ws):
    (ws / ".env.example").write_text("KEY=")
    assert tools.read_file(".env.example") == "KEY="


def test_search_codebase_does_not_reveal_env_files(tools, ws):
    (ws / ".env").write_text("NVIDIA_API_KEY=secret-value")
    (ws / "a.py").write_text("print('hi')")
    assert tools.search_codebase("secret-value") == "No match found"


def test_search_codebase_returns_relative_paths(tools, ws):
    (ws / "sub").mkdir()
    (ws / "sub" / "a.py").write_text("needle")
    assert tools.search_codebase("needle").splitlines()[0] == "sub/a.py"


def test_search_codebase_skips_unreadable_and_oversized_files(tools, ws, monkeypatch):
    (ws / "big.txt").write_text("needle" * 10)
    (ws / "bin.dat").write_bytes(b"\xff\xfe\x00needle")
    (ws / "ok.py").write_text("needle")
    monkeypatch.setattr("guardrails.MAX_READ_BYTES", 20)
    result = tools.search_codebase("needle")
    assert result.splitlines()[0] == "ok.py"
    assert "big.txt" not in result and "bin.dat" not in result


# ---- delete_file ----

def test_delete_file_removes_a_file(tools, ws):
    (ws / "gone.txt").write_text("x")
    assert tools.delete_file("gone.txt") == "Deleted gone.txt"
    assert not (ws / "gone.txt").exists()


def test_delete_file_refuses_path_outside_workspace(tools, ws):
    outside = ws.parent / "outside.txt"
    outside.write_text("keep")
    result = tools.delete_file("../outside.txt")
    assert "Refused to delete" in result and "escapes the workspace" in result
    assert outside.exists()


@pytest.mark.parametrize("name", [".env", ".git/config", "keys/server.pem"])
def test_delete_file_refuses_protected_files(tools, ws, name):
    target = ws / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    assert "Refused to delete" in tools.delete_file(name)
    assert target.exists()


def test_delete_file_refuses_directories(tools, ws):
    (ws / "sub").mkdir()
    assert "not a file" in tools.delete_file("sub")
    assert (ws / "sub").exists()


def test_delete_file_reports_missing_file(tools):
    assert "not a file" in tools.delete_file("nope.txt")


def test_delete_problem_is_none_for_a_normal_file(tools, ws):
    (ws / "ok.txt").write_text("x")
    assert tools.delete_problem("ok.txt") is None