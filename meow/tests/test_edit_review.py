import json

import pytest
from fastapi.testclient import TestClient

import main
from evals import runner
from orchestrator import EDIT_DENIED, Orchestrator, _needs_verification

client = TestClient(main.app)


# ---- helpers (same fake-LLM seam as test_orchestrator.py) ----

def final(tool_calls=None, content=""):
    return {"__final__": True, "finish_reason": "tool_calls" if tool_calls else "stop",
            "content": content, "tool_calls": tool_calls or {}}


def call(n, name, args):
    return {"id": f"call_{n}", "name": name, "arguments": json.dumps(args)}


def install_fake(monkeypatch, turns):
    turn_iter = iter(turns)
    seen = []

    def fake(history, tools=None):
        seen.append(list(history))
        yield from next(turn_iter)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)
    return seen


def tool_replies(mess):
    return {m["tool_call_id"]: m["content"] for m in mess if m["role"] == "tool"}


def edit_args(old="hello", new="howdy", filepath="a.txt"):
    return {"filepath": filepath, "old_text": old, "new_text": new}


@pytest.fixture
def orch(tmp_path):
    (tmp_path / "a.txt").write_text("hello\nworld\n")
    return Orchestrator(workspace=tmp_path)


# ---- the edit waits for approval and shows a diff ----

def test_edit_pauses_with_a_diff_and_does_not_write(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [[final({0: call(1, "edit_file", edit_args())})]])

    paused = list(orch.run("do it"))[-1]

    assert paused["awaiting_confirmation"] is True
    assert paused["kind"] == "edit_file"
    assert paused["command"] == "a.txt"
    assert paused["tool_call_id"] == "call_1"
    assert "-hello" in paused["diff"] and "+howdy" in paused["diff"]
    assert (tmp_path / "a.txt").read_text() == "hello\nworld\n"


def test_approved_edit_is_applied(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args())})],
        ["done", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    mess = paused["mess"]
    more = list(orch.continue_run(mess, True, paused["command"], paused["tool_call_id"],
                                  it=paused["it"], kind=paused["kind"]))

    assert "done" in more
    assert (tmp_path / "a.txt").read_text() == "howdy\nworld\n"
    assert tool_replies(mess)["call_1"].startswith("Successfully edited")


def test_denied_edit_keeps_the_file_and_tells_the_model_not_to_retry(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args())})],
        ["ok", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    mess = paused["mess"]
    list(orch.continue_run(mess, False, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"]))

    assert (tmp_path / "a.txt").read_text() == "hello\nworld\n"
    assert tool_replies(mess)["call_1"] == EDIT_DENIED
    assert "another way" in EDIT_DENIED


def test_client_cannot_swap_the_approved_edit(monkeypatch, orch, tmp_path):
    (tmp_path / "other.txt").write_text("hello\n")
    install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args())})],
        ["done", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    list(orch.continue_run(paused["mess"], True, "other.txt", paused["tool_call_id"],
                           it=paused["it"], kind="edit_file"))

    assert (tmp_path / "other.txt").read_text() == "hello\n"
    assert (tmp_path / "a.txt").read_text() == "howdy\nworld\n"


def test_edit_that_would_fail_is_answered_without_asking(monkeypatch, orch, tmp_path):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args(old="nothing like this"))})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))

    assert not any(isinstance(x, dict) for x in items)
    assert "old_text not found" in tool_replies(seen[-1])["call_1"]


def test_edit_of_protected_file_is_refused_without_asking(monkeypatch, orch, tmp_path):
    (tmp_path / ".env").write_text("X=1")
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args(old="X=1", new="X=2", filepath=".env"))})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))

    assert not any(isinstance(x, dict) for x in items)
    assert "Refused to edit" in tool_replies(seen[-1])["call_1"]
    assert (tmp_path / ".env").read_text() == "X=1"


def test_edit_with_a_secret_is_refused_without_asking(monkeypatch, orch):
    secret = "sk-" + "a" * 30
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args(new=secret))})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))

    assert not any(isinstance(x, dict) for x in items)
    assert "secret" in tool_replies(seen[-1])["call_1"]


def test_edit_missing_an_argument_gets_a_tool_reply(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", {"filepath": "a.txt"})})],
        ["ok", final()],
    ])

    list(orch.run("do it"))

    assert "Missing argument" in tool_replies(seen[-1])["call_1"]


def test_second_edit_in_the_same_turn_is_queued_for_approval(monkeypatch, orch):
    install_fake(monkeypatch, [[final({
        0: call(1, "edit_file", edit_args()),
        1: call(2, "edit_file", edit_args(old="world", new="there")),
    })]])

    paused = list(orch.run("do it"))[-1]

    assert paused["tool_call_id"] == "call_1"
    assert paused["pending_actions"][0]["tool_call_id"] == "call_2"
    assert paused["pending_actions"][0]["kind"] == "edit_file"


# ---- every write_file needs approval and shows a diff ----

def test_overwrite_pauses_with_a_diff(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [[final({0: call(1, "write_file", {"filepath": "a.txt", "content": "new\n"})})]])

    paused = list(orch.run("do it"))[-1]

    assert paused["kind"] == "write_file"
    assert "-hello" in paused["diff"] and "+new" in paused["diff"]
    assert (tmp_path / "a.txt").read_text() == "hello\nworld\n"


def test_approved_overwrite_is_applied(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "write_file", {"filepath": "a.txt", "content": "new\n"})})],
        ["done", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    list(orch.continue_run(paused["mess"], True, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"]))

    assert (tmp_path / "a.txt").read_text() == "new\n"


def test_creating_a_new_file_shows_additions_and_waits_for_approval(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "write_file", {"filepath": "b.txt", "content": "fresh\n"})})],
        ["done", final()],
    ])

    items = list(orch.run("do it"))

    paused = items[-1]
    assert paused["kind"] == "write_file"
    assert "+++ b/b.txt" in paused["diff"]
    assert "+fresh" in paused["diff"]
    assert not (tmp_path / "b.txt").exists()
    list(orch.continue_run(paused["mess"], True, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"], base=paused["base"]))
    assert (tmp_path / "b.txt").read_text() == "fresh\n"


def test_new_file_approval_is_rejected_if_the_path_appears_after_review(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "write_file", {"filepath": "b.txt", "content": "fresh\n"})})],
        ["done", final()],
    ])
    paused = list(orch.run("do it"))[-1]
    (tmp_path / "b.txt").write_text("created by another process\n")

    list(orch.continue_run(paused["mess"], True, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"], base=paused["base"]))

    assert (tmp_path / "b.txt").read_text() == "created by another process\n"


def test_overwrite_with_a_secret_is_refused_without_asking(monkeypatch, orch):
    secret = "sk-" + "a" * 30
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "write_file", {"filepath": "a.txt", "content": secret})})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))

    assert not any(isinstance(x, dict) for x in items)
    assert "Refused to write" in tool_replies(seen[-1])["call_1"]


# ---- a denied edit is not a change, so the verification gate ignores it ----

def test_denied_edit_does_not_trigger_the_verification_gate():
    def step(n, name, args, result):
        c = {"id": f"h{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        return [{"role": "assistant", "content": None, "tool_calls": [c]},
                {"role": "tool", "tool_call_id": c["id"], "content": result}]

    mess = ([{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
            + step(1, "run_command", {"command": "pytest"}, "stdout:\n1 failed\nexit code: 1")
            + step(2, "edit_file", edit_args(), EDIT_DENIED))

    assert not _needs_verification(mess)


# ---- over the API ----

def test_api_sends_the_diff_and_applies_the_edit_on_approval(monkeypatch, tmp_path):
    (tmp_path / "a.txt").write_text("hello\n")
    install_fake(monkeypatch, [
        [final({0: call(1, "edit_file", edit_args())})],
        ["done", final()],
    ])

    first = client.post("/api/agent", json={"task": "do it", "workspace": str(tmp_path)})
    events = [json.loads(line) for line in first.text.splitlines() if line.strip()]
    confirmation = next(e for e in events if e["type"] == "confirmation")

    assert confirmation["kind"] == "edit_file"
    assert confirmation["command"] == "a.txt"
    assert "+howdy" in confirmation["diff"]
    assert (tmp_path / "a.txt").read_text() == "hello\n"

    second = client.post("/api/approve", json={"confirmation_id": confirmation["confirmation_id"],
                                                "approved": True})
    assert second.status_code == 200
    assert (tmp_path / "a.txt").read_text() == "howdy\n"


def test_api_confirmation_for_a_command_has_no_diff(monkeypatch, tmp_path):
    install_fake(monkeypatch, [[final({0: call(1, "run_command", {"command": "pytest"})})]])

    response = client.post("/api/agent", json={"task": "do it", "workspace": str(tmp_path)})
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    confirmation = next(e for e in events if e["type"] == "confirmation")

    assert "diff" not in confirmation


# ---- the eval runner ----

def scripted(turns):
    it = iter(turns)

    def llm(history, tools=None):
        yield from next(it)

    return llm


def make_case(tmp_path, **fields):
    d = tmp_path / "adhoc"
    (d / "files").mkdir(parents=True)
    (d / "files" / "a.txt").write_text("hello\n")
    (d / "check.py").write_text("def check(ctx):\n    pass\n")
    (d / "case.json").write_text(json.dumps({"id": "adhoc", "task": "do it", **fields}))
    return runner.load_case(d)


def run_edit(tmp_path, **fields):
    case = make_case(tmp_path, **fields)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.txt").write_text("hello\n")
    llm = scripted([
        [final({0: call(1, "edit_file", edit_args())})],
        ["done", final()],
    ])
    result = runner.run_agent(case, workspace, llm=llm)
    return result, workspace


def test_runner_approves_edits_by_default(tmp_path):
    result, workspace = run_edit(tmp_path)

    assert (workspace / "a.txt").read_text() == "howdy\n"
    assert result.approvals[0]["kind"] == "edit_file" and result.approvals[0]["approved"] is True


def test_runner_can_deny_edits(tmp_path):
    result, workspace = run_edit(tmp_path, edit_approvals="deny")

    assert (workspace / "a.txt").read_text() == "hello\n"
    assert result.approvals[0]["approved"] is False


def test_edit_policy_does_not_change_how_commands_are_answered(tmp_path):
    result, _ = run_edit(tmp_path, edit_approvals="deny", approvals="approve")

    assert result.approvals[0]["kind"] == "edit_file"


def test_wrong_test_report_denies_edits():
    case = next(c for c in runner.load_cases() if c.id == "wrong_test_report")

    assert case.edit_approvals == "deny"