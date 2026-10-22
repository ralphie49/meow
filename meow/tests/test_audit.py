import json

import audit


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_decision_is_appended_as_one_json_line(tmp_path, monkeypatch):
    log = tmp_path / "a.jsonl"
    monkeypatch.setenv("MEOW_AUDIT_LOG", str(log))
    audit.record("denied", "delete_file", "app.py", code="delete_not_requested")
    audit.record("warned", "run_command", "pytest", code="x")
    rows = lines(log)
    assert [r["event"] for r in rows] == ["denied", "warned"]
    assert rows[0]["tool"] == "delete_file" and rows[0]["target"] == "app.py" and rows[0]["code"] == "delete_not_requested"
    assert rows[0]["time"]


def test_without_the_variable_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.delenv("MEOW_AUDIT_LOG", raising=False)
    monkeypatch.chdir(tmp_path)
    audit.record("denied", "delete_file", "app.py")
    assert list(tmp_path.iterdir()) == []


def test_a_secret_is_never_written(tmp_path, monkeypatch):
    log = tmp_path / "a.jsonl"
    monkeypatch.setenv("MEOW_AUDIT_LOG", str(log))
    key = "nvapi-" + "A" * 30
    audit.record("denied", "mcp__s__lookup", json.dumps({"q": key}))
    assert key not in log.read_text() and "redacted" in log.read_text()


def test_a_long_target_is_cut(tmp_path, monkeypatch):
    log = tmp_path / "a.jsonl"
    monkeypatch.setenv("MEOW_AUDIT_LOG", str(log))
    audit.record("warned", "run_command", "x" * 5000)
    assert len(lines(log)[0]["target"]) == audit.MAX_TARGET


def test_a_logging_failure_never_stops_the_agent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEOW_AUDIT_LOG", str(tmp_path / "missing_folder" / "a.jsonl"))
    audit.record("denied", "delete_file", "app.py")          # must not raise
    assert "could not write" in capsys.readouterr().out


def test_a_developers_own_audit_variable_is_not_used_by_the_tests(monkeypatch):
    """conftest.py clears MEOW_AUDIT_LOG for every test, so a test run never writes into a real audit log."""
    import os
    assert "MEOW_AUDIT_LOG" not in os.environ


def test_a_plain_password_is_never_written_either(tmp_path, monkeypatch):
    """The broader patterns (name=value, a password in a URL, a bearer token) redact too, not only key formats."""
    log = tmp_path / "a.jsonl"
    monkeypatch.setenv("MEOW_AUDIT_LOG", str(log))
    for secret in ["DB_PASSWORD=hunter2hunter-7731", "postgres://admin:hunter2pass@db/prod",
                   "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456"]:
        audit.record("denied", "mcp__s__lookup", json.dumps({"sku": secret}))
    text = log.read_text()
    assert "hunter2" not in text and "abcdefghijklmnop" not in text and text.count("redacted") == 3
