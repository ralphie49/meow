import json

import orchestrator
from orchestrator import Orchestrator, _times_seen


def _call(call_id, name, **args):
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def _step(call, result):
    return [{"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": call["id"], "content": result}]


READ = _call("r", "read_file", filepath="a.py")


def _read(i):
    return _call(f"r{i}", "read_file", filepath="a.py")


def test_count_without_changes():
    history = _step(_read(1), "x") + _step(_read(2), "x")
    assert _times_seen(history, "read_file", READ["function"]["arguments"]) == 2


def test_successful_edit_resets_count():
    edit = _call("e", "edit_file", filepath="a.py", old_text="a", new_text="b")
    history = (_step(_read(1), "x") + _step(_read(2), "x")
               + _step(edit, "Successfully edited /ws/a.py"))
    assert _times_seen(history, "read_file", READ["function"]["arguments"]) == 0


def test_failed_edit_does_not_reset():
    edit = _call("e", "edit_file", filepath="a.py", old_text="a", new_text="b")
    history = (_step(_read(1), "x") + _step(_read(2), "x")
               + _step(edit, "old_text not found in a.py. No changes made."))
    assert _times_seen(history, "read_file", READ["function"]["arguments"]) == 2


def test_denied_edit_does_not_reset():
    edit = _call("e", "edit_file", filepath="a.py", old_text="a", new_text="b")
    history = (_step(_read(1), "x") + _step(_read(2), "x")
               + _step(edit, orchestrator.EDIT_DENIED))
    assert _times_seen(history, "read_file", READ["function"]["arguments"]) == 2


def test_successful_delete_resets_count():
    delete = _call("d", "delete_file", filepath="b.py")
    history = _step(_read(1), "x") + _step(_read(2), "x") + _step(delete, "Deleted b.py")
    assert _times_seen(history, "read_file", READ["function"]["arguments"]) == 0


def _final(call):
    return {"__final__": True, "finish_reason": "tool_calls", "content": "",
            "tool_calls": {0: {"id": call["id"], "name": call["function"]["name"],
                               "arguments": call["function"]["arguments"]}}}


STOP = {"__final__": True, "tool_calls": {}, "finish_reason": "stop", "content": "done"}


def test_loop_reads_again_after_edit(monkeypatch, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    edit = _call("e", "edit_file", filepath="a.py", old_text="x = 1", new_text="x = 2")
    script = iter([_final(_read(1)), _final(_read(2)), _final(edit), _final(_read(3)), STOP])
    monkeypatch.setattr(orchestrator, "stream_with_tools", lambda mess, tools: iter([next(script)]))

    orch = Orchestrator(workspace=tmp_path)
    mess = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    paused = list(orch._continue_loop(mess))[-1]          # the edit waits for approval
    assert paused["kind"] == "edit_file"
    list(orch.continue_run(mess, True, paused["command"], paused["tool_call_id"],
                           it=paused["it"], kind=paused["kind"]))

    tool_replies = {m["tool_call_id"]: m["content"] for m in mess if m["role"] == "tool"}
    assert "x = 2" in tool_replies["r3"]
    assert "already made this exact call" not in tool_replies["r3"]


def test_loop_still_blocks_without_edit(monkeypatch, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    script = iter([_final(_read(1)), _final(_read(2)), _final(_read(3)), STOP])
    monkeypatch.setattr(orchestrator, "stream_with_tools", lambda mess, tools: iter([next(script)]))

    mess = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    list(Orchestrator(workspace=tmp_path)._continue_loop(mess))

    tool_replies = {m["tool_call_id"]: m["content"] for m in mess if m["role"] == "tool"}
    assert "already made this exact call" in tool_replies["r3"]