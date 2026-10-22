import copy
import json

import config
from context import estimate_tokens, fit_to_budget
from orchestrator import VERIFY_GATE, Orchestrator


def assistant_call(call_id, name, args):
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": call_id, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)}}]}


def tool(call_id, text):
    return {"role": "tool", "tool_call_id": call_id, "content": text}


def conversation(n_reads, size=8000):
    mess = [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]
    for i in range(n_reads):
        mess.append(assistant_call(f"c{i}", "read_file", {"filepath": f"f{i}.py"}))
        mess.append(tool(f"c{i}", f"file {i}\n" + "x" * size))
    return mess


def pairing_ok(mess):
    for i, m in enumerate(mess):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            ids = [tc["id"] for tc in m["tool_calls"]]
            replies = [x["tool_call_id"] for x in mess[i + 1:i + 1 + len(ids)] if x["role"] == "tool"]
            if replies != ids:
                return False
    return True


def test_under_budget_returns_the_same_object():
    mess = conversation(2, size=100)
    view, info = fit_to_budget(mess, 10_000)
    assert view is mess and info["shortened"] == 0


def test_over_budget_shortens_old_results_and_keeps_recent_ones():
    mess = conversation(10)
    original = copy.deepcopy(mess)
    view, info = fit_to_budget(mess, 6_000)
    assert mess == original                                  # the real history is untouched
    assert info["after"] < info["before"] and info["shortened"] > 0
    assert estimate_tokens(view) <= 6_000
    assert "left out to save context" in view[3]["content"]  # oldest result
    assert view[-1]["content"] == mess[-1]["content"]        # newest result kept in full
    assert pairing_ok(view)
    assert view[0] == mess[0] and view[1] == mess[1]         # system and user messages


def test_shortens_only_as_much_as_needed():
    mess = conversation(10)
    full = estimate_tokens(mess)
    view, info = fit_to_budget(mess, full - 1500)
    assert 0 < info["shortened"] < 6


def test_big_write_arguments_are_shortened_and_stay_valid_json():
    big = "line\n" * 4000
    mess = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"},
            assistant_call("w", "write_file", {"filepath": "big.py", "content": big}),
            tool("w", "Successfully wrote big.py")]
    for i in range(5):
        mess += [assistant_call(f"r{i}", "read_file", {"filepath": "a"}), tool(f"r{i}", "small")]
    view, info = fit_to_budget(mess, 1_000)
    args = json.loads(view[2]["tool_calls"][0]["function"]["arguments"])
    assert args["filepath"] == "big.py" and len(args["content"]) < 300
    assert json.loads(mess[2]["tool_calls"][0]["function"]["arguments"])["content"] == big


def test_gives_up_gracefully_when_nothing_more_can_be_cut():
    mess = [{"role": "system", "content": "s"}, {"role": "user", "content": "u" * 40_000}]
    view, info = fit_to_budget(mess, 100)
    assert view[1]["content"] == "u" * 40_000 and pairing_ok(view)


# ---- the gates still see the whole history ----

def final(tool_calls=None, content=""):
    return {"__final__": True, "finish_reason": "tool_calls" if tool_calls else "stop",
            "content": content, "tool_calls": tool_calls or {}}


def call(call_id, name, args):
    return {"id": call_id, "name": name, "arguments": json.dumps(args)}


def test_verification_gate_still_fires_when_old_results_were_cut(monkeypatch, tmp_path):
    """A test run that was shortened out of the model's view must still count for the gate."""
    monkeypatch.setattr(config, "CONTEXT_TOKENS", 50)       # everything gets cut
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (tmp_path / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    orch = Orchestrator(workspace=tmp_path)
    monkeypatch.setattr(orch.tools, "run_command",
                        lambda c: "stdout:\n1 failed\nstderr:\n\nexit code: 1")
    seen = []
    turns = iter([
        [final({0: call("a1", "run_command", {"command": "pytest"})})],
        [final({0: call("a2", "edit_file", {"filepath": "calc.py", "old_text": "a - b", "new_text": "a + b"})})],
        ["All fixed.", final(content="All fixed.")],      # tries to finish without re-running -> gated
        ["rerunning", final({0: call("a3", "run_command", {"command": "pytest"})})],
        ["done", final()],
    ])

    def fake(history, tools=None):
        seen.append(history)
        yield from next(turns)

    monkeypatch.setattr("orchestrator.stream_with_tools", fake)

    def drive(gen):
        paused = None
        for piece in gen:
            if isinstance(piece, dict):
                paused = piece
        return paused

    p = drive(orch.run("fix add"))
    while p:
        p = drive(orch.continue_run(p["mess"], True, p["command"], p["tool_call_id"],
                                    it=p["it"], kind=p["kind"], base=p.get("base")))
    full = seen[-1]
    assert any(m.get("content") == VERIFY_GATE for m in full)
    assert (tmp_path / "calc.py").read_text().count("a + b") == 1
    assert all(pairing_ok(h) for h in seen)
