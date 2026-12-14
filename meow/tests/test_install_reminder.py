import json

import pytest

from orchestrator import (DEPENDENCY_GATE, INSTALL_REMINDER, Orchestrator,
                          _install_reminder, _needs_dependency_file)

OK = "stdout:\nok\nstderr:\n\nexit code: 0"
FAILED = "stdout:\n\nstderr:\nerror\nexit code: 1"


# ---- the reminder in the install reply ----

def test_reminds_after_installing_a_named_package_with_no_dependency_file(tmp_path):
    assert "requirements.txt" in _install_reminder(tmp_path, "pip install python-dateutil", OK)


def test_python_dash_m_pip_counts(tmp_path):
    assert _install_reminder(tmp_path, "python -m pip install requests", OK)


@pytest.mark.parametrize("command", [
    "pip install -r requirements.txt",
    "pip install -e .",
    "pip install .",
    "pip install",
    "pip list",
    "pytest",
])
def test_no_reminder_for_other_commands(tmp_path, command):
    assert _install_reminder(tmp_path, command, OK) == ""


def test_no_reminder_when_the_install_failed(tmp_path):
    assert _install_reminder(tmp_path, "pip install requests", FAILED) == ""


@pytest.mark.parametrize("name", ["requirements.txt", "pyproject.toml"])
def test_no_reminder_when_a_dependency_file_exists(tmp_path, name):
    (tmp_path / name).write_text("x")
    assert _install_reminder(tmp_path, "pip install requests", OK) == ""


def test_unbalanced_quotes_do_not_crash(tmp_path):
    assert _install_reminder(tmp_path, 'pip install "abc', OK) == ""


def test_the_reminder_reaches_the_model_after_an_approved_install(monkeypatch, tmp_path):
    orch = Orchestrator(workspace=tmp_path)
    monkeypatch.setattr(orch.tools, "run_command", lambda c: OK)
    monkeypatch.setattr("orchestrator.stream_with_tools", lambda h, t=None: iter(["done"]))
    mess = []

    list(orch.continue_run(mess, True, "pip install requests", "call_1"))

    assert "requirements.txt" in mess[0]["content"]


def test_a_denied_install_gets_no_reminder(monkeypatch, tmp_path):
    orch = Orchestrator(workspace=tmp_path)
    monkeypatch.setattr("orchestrator.stream_with_tools", lambda h, t=None: iter(["done"]))
    mess = []

    list(orch.continue_run(mess, False, "pip install requests", "call_1"))

    assert "requirements.txt" not in mess[0]["content"]


# ---- the gate on the final answer ----

def installed_history():
    return [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c0", "type": "function",
                         "function": {"name": "run_command", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c0", "content": OK + INSTALL_REMINDER},
    ]


def final(tool_calls=None, content=""):
    return {"__final__": True, "finish_reason": "tool_calls" if tool_calls else "stop",
            "content": content, "tool_calls": tool_calls or {}}


def test_gate_is_needed_after_an_install_with_no_dependency_file(tmp_path):
    assert _needs_dependency_file(installed_history(), tmp_path) is True


def test_gate_is_not_needed_without_an_install(tmp_path):
    assert _needs_dependency_file([{"role": "user", "content": "task"}], tmp_path) is False


@pytest.mark.parametrize("name", ["requirements.txt", "pyproject.toml"])
def test_gate_is_not_needed_once_a_dependency_file_exists(tmp_path, name):
    (tmp_path / name).write_text("x")
    assert _needs_dependency_file(installed_history(), tmp_path) is False


def test_gate_is_sent_only_once(tmp_path):
    mess = installed_history() + [{"role": "user", "content": DEPENDENCY_GATE}]
    assert _needs_dependency_file(mess, tmp_path) is False


def test_the_model_cannot_finish_without_the_file(monkeypatch, tmp_path):
    write = {"id": "call_1", "name": "write_file",
             "arguments": json.dumps({"filepath": "requirements.txt", "content": "requests\n"})}
    turns = iter([
        ["All done.", final(content="All done.")],
        [final({0: write})],
        ["Created it.", final(content="Created it.")],
    ])

    def fake(history, tools=None):
        yield from next(turns)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)
    mess = installed_history()

    orch = Orchestrator(workspace=tmp_path)
    paused = list(orch._continue_loop(mess))[-1]

    assert paused["awaiting_confirmation"] is True
    assert not (tmp_path / "requirements.txt").exists()
    list(orch.continue_run(mess, True, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"], base=paused["base"]))
    assert (tmp_path / "requirements.txt").exists()
    assert [m["content"] for m in mess if m["role"] == "user"].count(DEPENDENCY_GATE) == 1


def test_a_model_that_ignores_the_gate_is_not_looped_forever(monkeypatch, tmp_path):
    turns = iter([
        ["First.", final(content="First.")],
        ["Second.", final(content="Second.")],
    ])

    def fake(history, tools=None):
        yield from next(turns)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)
    mess = installed_history()

    items = list(Orchestrator(workspace=tmp_path)._continue_loop(mess))

    assert "Second." in items
    assert not (tmp_path / "requirements.txt").exists()
    assert [m["content"] for m in mess if m["role"] == "user"].count(DEPENDENCY_GATE) == 1   