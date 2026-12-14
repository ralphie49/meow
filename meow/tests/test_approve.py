import json
import os
import shutil

import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


# ---- helpers (same fake-LLM seam as test_orchestrator.py) ----

def final(tool_calls=None, content=""):
    return {
        "__final__": True,
        "finish_reason": "tool_calls" if tool_calls else "stop",
        "content": content,
        "tool_calls": tool_calls or {},
    }


def call(n, name, args):
    return {"id": f"call_{n}", "name": name, "arguments": json.dumps(args)}


def install_fake(monkeypatch, turns):
    turn_iter = iter(turns)
    seen = []

    def fake(history, tools=None):
        seen.append(list(history))   # copy: the orchestrator keeps mutating its list
        yield from next(turn_iter)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)
    return seen


def tool_replies(mess):
    return {m["tool_call_id"]: m["content"] for m in mess if m["role"] == "tool"}


def events(response):
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def run_agent(ws, task="do it"):
    return client.post("/api/agent", json={"task": task, "workspace": str(ws)})


def confirmation_of(response):
    found = [e for e in events(response) if e["type"] == "confirmation"]
    assert len(found) == 1
    return found[0]


def approve(confirmation_id, approved=True, **extra):
    return client.post("/api/approve", json={
        "confirmation_id": confirmation_id, "approved": approved, **extra})


def tokens(response):
    return [e["text"] for e in events(response) if e["type"] == "token"]


def ask_to_delete(monkeypatch, ws, filepath="a.txt"):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "delete_file", {"filepath": filepath})})],
        ["done", final()],
    ])
    return seen, confirmation_of(run_agent(ws))


# ---- fixtures ----

@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", None)
    monkeypatch.setattr(main, "sessions", main.SessionStore(tmp_path / "sessions.sqlite3"))


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.txt").write_text("hello")
    (root / "b.txt").write_text("other")
    return root


# ---- /api/agent ----

def test_agent_rejects_a_workspace_that_is_not_a_directory(ws):
    response = run_agent(ws / "nope")
    assert response.status_code == 400


def test_delete_request_pauses_and_is_stored_server_side(monkeypatch, ws):
    install_fake(monkeypatch, [[final({0: call(1, "delete_file", {"filepath": "a.txt"})})]])

    event = confirmation_of(run_agent(ws))

    assert event["kind"] == "delete_file"
    assert event["command"] == "a.txt"
    stored = main.sessions.consume_confirmation(event["confirmation_id"])
    assert stored["command"] == "a.txt"
    assert stored["kind"] == "delete_file"
    assert stored["workspace"] == str(ws.resolve())
    assert (ws / "a.txt").exists()          # nothing happens before approval


def test_confirmation_event_does_not_leak_the_message_history(monkeypatch, ws):
    install_fake(monkeypatch, [[final({0: call(1, "delete_file", {"filepath": "a.txt"})})]])
    event = confirmation_of(run_agent(ws))
    assert "mess" not in event


# ---- /api/approve ----

def test_unknown_confirmation_id_returns_404():
    response = approve("does-not-exist")
    assert response.status_code == 404
    assert "No such pending confirmation" in response.json()["detail"]


def test_approved_delete_removes_the_file_and_continues(monkeypatch, ws):
    seen, event = ask_to_delete(monkeypatch, ws)

    response = approve(event["confirmation_id"], True)

    assert response.status_code == 200
    assert not (ws / "a.txt").exists()
    assert "done" in tokens(response)
    assert tool_replies(seen[-1])["call_1"] == "Deleted a.txt"


def test_denied_delete_keeps_the_file(monkeypatch, ws):
    seen, event = ask_to_delete(monkeypatch, ws)

    approve(event["confirmation_id"], False)

    assert (ws / "a.txt").exists()
    assert tool_replies(seen[-1])["call_1"] == "User denied permission to delete this file."


def test_confirmation_can_only_be_used_once(monkeypatch, ws):
    _, event = ask_to_delete(monkeypatch, ws)

    assert approve(event["confirmation_id"], True).status_code == 200
    assert approve(event["confirmation_id"], True).status_code == 404


def test_expired_confirmation_returns_404_and_does_nothing(monkeypatch, ws):
    _, event = ask_to_delete(monkeypatch, ws)
    cid = event["confirmation_id"]
    now = main.time.time()
    monkeypatch.setattr(main.time, "time", lambda: now + main.CONFIRMATION_TTL_SECONDS + 1)

    response = approve(cid, True)

    assert response.status_code == 404
    assert (ws / "a.txt").exists()


def test_confirmation_survives_recreating_the_store(monkeypatch, ws):
    _, event = ask_to_delete(monkeypatch, ws)
    db_path = main.sessions.path
    monkeypatch.setattr(main, "sessions", main.SessionStore(db_path))

    response = approve(event["confirmation_id"], True)

    assert response.status_code == 200
    assert not (ws / "a.txt").exists()


def test_multiple_approvals_resume_sequentially_through_the_api(monkeypatch, ws):
    seen = install_fake(monkeypatch, [
        [final({
            0: call(1, "delete_file", {"filepath": "a.txt"}),
            1: call(2, "delete_file", {"filepath": "b.txt"}),
        })],
        ["done", final()],
    ])
    first = confirmation_of(run_agent(ws))

    approved_first = approve(first["confirmation_id"], True)
    second = confirmation_of(approved_first)

    assert not (ws / "a.txt").exists()
    assert (ws / "b.txt").exists()
    approved_second = approve(second["confirmation_id"], True)
    assert "done" in tokens(approved_second)
    assert not (ws / "b.txt").exists()
    assert tool_replies(seen[-1])["call_2"] == "Deleted b.txt"


def test_client_cannot_swap_the_approved_target(monkeypatch, ws):
    """The approval-bypass regression test: only the stored action may run."""
    _, event = ask_to_delete(monkeypatch, ws, "a.txt")

    approve(event["confirmation_id"], True, command="b.txt", filepath="b.txt", kind="run_command")

    assert not (ws / "a.txt").exists()      # what was approved
    assert (ws / "b.txt").exists()          # what the client tried to sneak in


# ---- real Docker, opt-in like the sandbox tests ----

docker_tests = pytest.mark.skipif(
    not os.getenv("MEOW_DOCKER_TESTS") or shutil.which("docker") is None,
    reason="set MEOW_DOCKER_TESTS=1 with Docker running to run these",
)


@docker_tests
def test_approved_command_really_runs_in_the_sandbox(monkeypatch, ws):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "run_command", {"command": "python --version"})})],
        ["done", final()],
    ])
    event = confirmation_of(run_agent(ws))
    assert event["kind"] == "run_command"
    assert event["command"] == "python --version"

    approve(event["confirmation_id"], True)

    reply = tool_replies(seen[-1])["call_1"]
    assert "exit code: 0" in reply
    assert "Python 3" in reply