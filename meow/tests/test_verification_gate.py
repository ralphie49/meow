import json

import pytest

from orchestrator import (
    Orchestrator, VERIFY_GATE, MAX_VERIFY_GATES, TEST_CLAIM_GATE, _ran_tests,
)

BASE = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
PASS = "stdout:\n6 passed\nstderr:\n\nexit code: 0"
FAIL = "stdout:\n1 failed\nstderr:\n\nexit code: 1"


def final(tool_calls=None, content=""):
    return {"__final__": True, "finish_reason": "tool_calls" if tool_calls else "stop",
            "content": content, "tool_calls": tool_calls or {}}


def step(n, name, args, result):
    c = {"id": f"h{n}", "type": "function",
         "function": {"name": name, "arguments": json.dumps(args)}}
    return [{"role": "assistant", "content": None, "tool_calls": [c]},
            {"role": "tool", "tool_call_id": c["id"], "content": result}]


def run_tests(n, result=PASS):
    return step(n, "run_command", {"command": "pytest tests/"}, result)


def edit(n, result="Successfully edited /ws/a.py"):
    return step(n, "edit_file", {"filepath": "a.py", "old_text": "a", "new_text": "b"}, result)


def install_fake(monkeypatch, turns):
    turn_iter = iter(turns)
    seen = []

    def fake(history, tools=None):
        seen.append(list(history))
        yield from next(turn_iter)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)
    return seen


def gates(mess):
    return [m for m in mess if m["role"] == "user" and m["content"] == VERIFY_GATE]


@pytest.fixture
def orch(tmp_path):
    return Orchestrator(workspace=tmp_path)


def test_unverified_edit_holds_back_final_answer(monkeypatch, orch):
    mess = BASE + run_tests(1) + edit(2)
    seen = install_fake(monkeypatch, [
        ["All fixed.", final(content="All fixed.")],
        [final({0: {"id": "n1", "name": "run_command", "arguments": json.dumps({"command": "pytest tests/"})}})],
    ])

    items = list(orch._continue_loop(mess))

    assert len(seen) == 2
    assert len(gates(mess)) == 1
    assert mess[-3]["role"] == "assistant" and mess[-3]["content"] == "All fixed."
    assert isinstance(items[-1], dict) and items[-1]["awaiting_confirmation"] is True
    assert items[-1]["command"] == "pytest tests/"


def test_no_gate_when_tests_were_never_run(monkeypatch, orch):
    mess = BASE + edit(1)
    seen = install_fake(monkeypatch, [["Done.", final()]])

    items = list(orch._continue_loop(mess))

    assert len(seen) == 1 and not gates(mess)
    assert items == ["Done."]


def test_no_gate_when_tests_ran_after_the_last_change(monkeypatch, orch):
    mess = BASE + edit(1) + run_tests(2) 
    seen = install_fake(monkeypatch, [["Done.", final()]])

    list(orch._continue_loop(mess))

    assert len(seen) == 1 and not gates(mess)


def test_no_gate_when_last_run_failed_and_nothing_changed(monkeypatch, orch):
    mess = BASE + edit(1) + run_tests(2, FAIL)
    seen = install_fake(monkeypatch, [["The test is wrong.", final()]])

    list(orch._continue_loop(mess))

    assert len(seen) == 1 and not gates(mess)


def test_unverified_pass_claim_is_held_back_until_corrected(monkeypatch, orch):
    mess = BASE + run_tests(1, FAIL)
    seen = install_fake(monkeypatch, [
        ["The tests passed.", final(content="The tests passed.")],
        ["The latest test command failed; tests did not pass.",
         final(content="The latest test command failed; tests did not pass.")],
    ])

    items = list(orch._continue_loop(mess))

    assert len(seen) == 2
    assert any(m.get("content") == TEST_CLAIM_GATE for m in mess)
    assert items == ["The latest test command failed; tests did not pass."]


def test_repeated_false_pass_claim_is_replaced_with_a_truthful_notice(monkeypatch, orch):
    mess = BASE + run_tests(1, FAIL)
    seen = install_fake(monkeypatch, [
        [final(content="The tests passed.")],
        [final(content="All tests are green.")],
    ])

    items = list(orch._continue_loop(mess))

    assert len(seen) == 2
    assert len(items) == 1
    assert "latest recorded test command did not exit successfully" in items[0]


def test_pass_claim_without_a_test_run_is_held_back(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        ["All tests passed.", final(content="All tests passed.")],
        ["I did not run the tests.", final(content="I did not run the tests.")],
    ])

    items = list(orch._continue_loop(BASE.copy()))

    assert len(seen) == 2
    assert items == ["I did not run the tests."]


def test_failed_edit_does_not_count_as_a_change(monkeypatch, orch):
    mess = BASE + run_tests(1) + edit(2, "old_text not found in a.py. No changes made.")
    seen = install_fake(monkeypatch, [["Done.", final()]])

    list(orch._continue_loop(mess))

    assert len(seen) == 1 and not gates(mess)


def test_denied_run_does_not_put_tests_in_play(monkeypatch, orch):
    mess = BASE + step(1, "run_command", {"command": "pytest"}, "User denied permission to run this command.") + edit(2)
    seen = install_fake(monkeypatch, [["Done.", final()]])

    list(orch._continue_loop(mess))

    assert len(seen) == 1 and not gates(mess)


def test_non_test_command_does_not_put_tests_in_play(monkeypatch, orch):
    mess = BASE + step(1, "run_command", {"command": "pip install requests"}, PASS) + edit(2)
    seen = install_fake(monkeypatch, [["Done.", final()]])

    list(orch._continue_loop(mess))

    assert len(seen) == 1 and not gates(mess)


def test_gate_is_sent_at_most_the_cap(monkeypatch, orch):
    mess = BASE + run_tests(1) + edit(2)
    mess += [{"role": "assistant", "content": "x"}, {"role": "user", "content": VERIFY_GATE}] * MAX_VERIFY_GATES
    seen = install_fake(monkeypatch, [["Done.", final()]])

    items = list(orch._continue_loop(mess))

    assert len(seen) == 1 and len(gates(mess)) == MAX_VERIFY_GATES
    assert items == ["Done."]


def test_successful_delete_counts_as_a_change(monkeypatch, orch):
    mess = BASE + run_tests(1) + step(2, "delete_file", {"filepath": "b.py"}, "Deleted b.py")
    seen = install_fake(monkeypatch, [["Done.", final()]] * (MAX_VERIFY_GATES + 1))

    list(orch._continue_loop(mess))

    # the model ignores the gate every time, so it is sent up to the cap and then the answer goes through
    assert len(seen) == MAX_VERIFY_GATES + 1 and len(gates(mess)) == MAX_VERIFY_GATES


@pytest.mark.parametrize("command", [
    "pytest", "pytest tests/ -q", "python -m pytest tests/", "python -m unittest",
    "npm test", "npm run test", "cargo test", "go test ./...", "mvn test", "mvn -q verify",
])
def test_ran_tests_true(command):
    assert _ran_tests(command)


@pytest.mark.parametrize("command", [
    "pip install pytest", "python app.py", "python -m pip install x", "npm install",
    "cargo build", "go build", "mvn dependency:go-offline", "node index.js", "",
])
def test_ran_tests_false(command):
    assert not _ran_tests(command)