import json

import pytest

from orchestrator import Orchestrator, MAX_ITERATIONS


def final(tool_calls=None, content=""):
    return {
        "__final__": True,
        "finish_reason": "tool_calls" if tool_calls else "stop",
        "content": content,
        "tool_calls": tool_calls or {},
    }


def call(n, name, args):
    arguments = args if isinstance(args, str) else json.dumps(args)
    return {"id": f"call_{n}", "name": name, "arguments": arguments}


def install_fake(monkeypatch, turns):
    turn_iter = iter(turns)
    seen = []

    def fake(history, tools=None):
        seen.append(history)
        yield from next(turn_iter)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)
    return seen


def tool_replies(mess):
    return {m["tool_call_id"]: m["content"] for m in mess if m["role"] == "tool"}


def assert_valid_history(mess):
    i = 0
    while i < len(mess):
        msg = mess[i]
        if msg["role"] == "assistant" and msg.get("tool_calls"):
            expected = sorted(tc["id"] for tc in msg["tool_calls"])
            j = i + 1
            replies = []
            while j < len(mess) and mess[j]["role"] == "tool":
                replies.append(mess[j]["tool_call_id"])
                j += 1
            assert sorted(replies) == expected
            i = j
        else:
            assert msg["role"] != "tool", f"orphan tool message at {i}"
            i += 1


@pytest.fixture
def orch(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    return Orchestrator(workspace=tmp_path)


def test_approval_calls_are_queued_until_each_action_is_reviewed(monkeypatch, orch):
    install_fake(monkeypatch, [[final({
        0: call(1, "read_file", {"filepath": "a.txt"}),
        1: call(2, "run_command", {"command": "pytest"}),
    })]])

    items = list(orch.run("do it"))
    paused = items[-1]

    assert isinstance(paused, dict)
    assert paused["awaiting_confirmation"] is True
    assert paused["tool_call_id"] == "call_2"
    assert paused["command"] == "pytest"
    assert paused["pending_actions"] == []

    mess = paused["mess"]
    assert [m["role"] for m in mess] == ["system", "user", "assistant", "tool"]
    assert len(mess[2]["tool_calls"]) == 2
    assert tool_replies(mess) == {"call_1": "hello"}


def test_history_is_valid_after_denied_command(monkeypatch, orch):
    install_fake(monkeypatch, [
        [final({
            0: call(1, "read_file", {"filepath": "a.txt"}),
            1: call(2, "run_command", {"command": "pytest"}),
        })],
        ["All done.", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    mess = paused["mess"]
    more = list(orch.continue_run(mess, False, "pytest", "call_2", it=paused["it"]))

    assert "All done." in more
    assert_valid_history(mess)
    assert tool_replies(mess)["call_2"] == "User denied permission to run this command."
    assert len([m for m in mess if m["role"] == "assistant"]) == 1


def test_second_command_in_same_turn_waits_for_its_own_approval(monkeypatch, orch):
    install_fake(monkeypatch, [[final({
        0: call(1, "run_command", {"command": "pytest"}),
        1: call(2, "run_command", {"command": "python --version"}),
    })]])

    paused = list(orch.run("do it"))[-1]

    assert paused["tool_call_id"] == "call_1"
    assert paused["pending_actions"][0]["tool_call_id"] == "call_2"
    assert paused["pending_actions"][0]["command"] == "python --version"
    assert "call_2" not in tool_replies(paused["mess"])


def test_approved_action_emits_the_next_approval_before_resuming_the_model(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({
            0: call(1, "run_command", {"command": "pytest"}),
            1: call(2, "delete_file", {"filepath": "a.txt"}),
        })],
        ["done", final()],
    ])
    ran = []
    monkeypatch.setattr(orch.tools, "run_command", lambda command: ran.append(command) or "exit code: 0")

    first = list(orch.run("do it"))[-1]
    second = list(orch.continue_run(
        first["mess"], True, first["command"], first["tool_call_id"], it=first["it"],
        pending_actions=first["pending_actions"],
    ))[-1]

    assert second["kind"] == "delete_file"
    assert second["tool_call_id"] == "call_2"
    assert ran == ["pytest"]
    assert "call_1" in tool_replies(second["mess"])
    assert len(seen) == 1


def test_invalid_json_arguments_get_a_tool_reply(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "read_file", "{not json")})],
        ["ok", final()],
    ])

    list(orch.run("do it"))
    mess = seen[-1]

    assert "Invalid arguments" in tool_replies(mess)["call_1"]
    assert_valid_history(mess)


def test_unknown_tool_gets_a_tool_reply(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "format_disk", {})})],
        ["ok", final()],
    ])

    list(orch.run("do it"))
    mess = seen[-1]

    assert "Unknown tool" in tool_replies(mess)["call_1"]
    assert_valid_history(mess)


def test_missing_argument_gets_a_tool_reply(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "read_file", {})})],
        ["ok", final()],
    ])

    list(orch.run("do it"))
    mess = seen[-1]

    assert "Missing argument" in tool_replies(mess)["call_1"]
    assert_valid_history(mess)


def test_llm_failure_is_reported_not_raised(monkeypatch, orch):
    def broken(history, tools=None):
        raise RuntimeError("boom")
        yield

    monkeypatch.setattr("orchestrator.stream_with_tools", broken)

    items = list(orch.run("do it"))

    assert any(isinstance(x, str) and "[LLM error" in x and "boom" in x for x in items)

def test_disallowed_command_is_rejected_without_asking(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "run_command", {"command": "echo hi"})})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))
    mess = seen[-1]

    assert not any(isinstance(x, dict) for x in items)
    assert "ok" in items
    assert "Command not allowed" in tool_replies(mess)["call_1"]
    assert_valid_history(mess)


def test_approved_command_runs_and_gets_a_tool_reply(monkeypatch, orch):
    install_fake(monkeypatch, [
        [final({0: call(1, "run_command", {"command": "pytest"})})],
        ["done", final()],
    ])
    ran = []
    monkeypatch.setattr(orch.tools, "run_command", lambda c: ran.append(c) or "stdout:\nok")

    paused = list(orch.run("do it"))[-1]
    mess = paused["mess"]
    more = list(orch.continue_run(mess, True, paused["command"], paused["tool_call_id"], it=paused["it"]))

    assert ran == ["pytest"]
    assert "done" in more
    assert tool_replies(mess)["call_1"] == "stdout:\nok"
    assert_valid_history(mess)


def test_server_start_is_blocked_without_approval_or_retry(monkeypatch, orch):
    seen = install_fake(monkeypatch, [[final({
        0: call(1, "run_command", {
            "command": "node -r ./backend/tracing.cjs backend/server.cjs"
        })
    })]])
    ran = []
    monkeypatch.setattr(orch.tools, "run_command", lambda command: ran.append(command))

    items = list(orch.run("run the backend server"))

    assert len(seen) == 1
    assert not any(isinstance(item, dict) and item.get("awaiting_confirmation") for item in items)
    assert not ran
    assert any("Run the command in your own terminal" in item for item in items if isinstance(item, str))
    assert "disposable sandbox" in tool_replies(seen[0])["call_1"]
    assert_valid_history(seen[0])


def test_max_iterations_stops_the_loop(monkeypatch, orch):
    turns = [[final({0: call(n, "read_file", {"filepath": "a.txt"})})] for n in range(MAX_ITERATIONS)]
    seen = install_fake(monkeypatch, turns)

    items = list(orch.run("do it"))

    assert len(seen) == MAX_ITERATIONS
    assert any(isinstance(x, str) and "Max iterations" in x for x in items)
    assert_valid_history(seen[-1])



def test_blocked_argument_is_rejected_with_reason(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "run_command", {"command": "python -c print(1)"})})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))
    mess = seen[-1]

    assert not any(isinstance(x, dict) for x in items)
    reply = tool_replies(mess)["call_1"]
    assert "Command not allowed" in reply and "-c" in reply
    assert_valid_history(mess)


def test_delete_file_pauses_for_approval(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [[final({0: call(1, "delete_file", {"filepath": "a.txt"})})]])

    paused = list(orch.run("do it"))[-1]

    assert paused["awaiting_confirmation"] is True
    assert paused["kind"] == "delete_file"
    assert paused["command"] == "a.txt"
    assert paused["tool_call_id"] == "call_1"
    assert (tmp_path / "a.txt").exists()


def test_approved_delete_removes_the_file(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "delete_file", {"filepath": "a.txt"})})],
        ["done", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    mess = paused["mess"]
    more = list(orch.continue_run(mess, True, paused["command"], paused["tool_call_id"],
                                  it=paused["it"], kind=paused["kind"]))

    assert not (tmp_path / "a.txt").exists()
    assert "done" in more
    assert "Deleted" in tool_replies(mess)["call_1"]
    assert_valid_history(mess)


def test_denied_delete_keeps_the_file(monkeypatch, orch, tmp_path):
    install_fake(monkeypatch, [
        [final({0: call(1, "delete_file", {"filepath": "a.txt"})})],
        ["ok", final()],
    ])

    paused = list(orch.run("do it"))[-1]
    mess = paused["mess"]
    list(orch.continue_run(mess, False, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"]))

    assert (tmp_path / "a.txt").exists()
    assert tool_replies(mess)["call_1"] == "User denied permission to delete this file."
    assert_valid_history(mess)


def test_delete_of_protected_file_is_refused_without_asking(monkeypatch, orch, tmp_path):
    (tmp_path / ".env").write_text("X=1")
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "delete_file", {"filepath": ".env"})})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))
    mess = seen[-1]

    assert not any(isinstance(x, dict) for x in items)
    assert "Refused to delete" in tool_replies(mess)["call_1"]
    assert (tmp_path / ".env").exists()
    assert_valid_history(mess)


def test_delete_of_missing_file_is_refused_without_asking(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "delete_file", {"filepath": "nope.txt"})})],
        ["ok", final()],
    ])

    items = list(orch.run("do it"))

    assert not any(isinstance(x, dict) for x in items)
    assert "not a file" in tool_replies(seen[-1])["call_1"]


def test_delete_without_filepath_gets_a_tool_reply(monkeypatch, orch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "delete_file", {})})],
        ["ok", final()],
    ])

    list(orch.run("do it"))

    assert "Refused to delete" in tool_replies(seen[-1])["call_1"]
    assert_valid_history(seen[-1])


def test_multiple_approval_actions_are_preserved(monkeypatch, orch):
    install_fake(monkeypatch, [[final({
        0: call(1, "run_command", {"command": "pytest"}),
        1: call(2, "delete_file", {"filepath": "a.txt"}),
    })]])

    paused = list(orch.run("do it"))[-1]

    assert paused["tool_call_id"] == "call_1"
    assert paused["kind"] == "run_command"
    assert paused["pending_actions"][0]["tool_call_id"] == "call_2"


def test_streamed_tool_turn_text_is_not_shown_as_a_final_answer(monkeypatch, orch):
    install_fake(monkeypatch, [
        ["I finished successfully.", final({0: call(1, "delete_file", {"filepath": "a.txt"})})],
        ["The file was deleted.", final()],
    ])

    first = list(orch.run("do it"))
    assert first == [first[-1]]
    assert isinstance(first[-1], dict)

    completed = list(orch.continue_run(first[-1]["mess"], True, first[-1]["command"],
                                       first[-1]["tool_call_id"], it=first[-1]["it"]))
    assert completed == ["The file was deleted."]