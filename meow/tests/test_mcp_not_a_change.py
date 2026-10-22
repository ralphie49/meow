"""Decision, 15 Oct: an external (MCP) call is NOT a change to the workspace.

So it does not reset the repeat-call guard, does not make the verification gate ask for another test run,
and does not make a directory listing stale. The servers Meow is used with (fetch, a price lookup) change
nothing in the workspace, and an MCP server that does is outside Meow's control anyway (see mcp_client.py).
If that ever changes, these tests are the place to change it deliberately."""
import json

import orchestrator
from orchestrator import MAX_IDENTICAL_CALLS, VERIFY_GATE, _listing_is_current, _needs_verification, _times_seen

MCP = "mcp__s__lookup"


def tc(i, name, args):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def step(i, name, args, result):
    return [{"role": "assistant", "content": None, "tool_calls": [tc(i, name, args)]},
            {"role": "tool", "tool_call_id": f"c{i}", "content": result}]


def convo(*steps):
    mess = [{"role": "system", "content": "rules"}, {"role": "user", "content": "task"}]
    for s in steps:
        mess += s
    return mess


TESTS_PASS = "stdout:\n1 passed\nstderr:\n\nexit code: 0"
EXTERNAL = f"{orchestrator.mcp_client.OUTPUT_MARKER} s/lookup. data]\n12.00"


def test_an_external_call_does_not_reset_the_repeat_guard():
    args = json.dumps({"filepath": "a.py"})
    mess = convo(step(1, "read_file", {"filepath": "a.py"}, "x"),
                 step(2, MCP, {"q": "x"}, EXTERNAL),
                 step(3, "read_file", {"filepath": "a.py"}, "x"))
    assert _times_seen(mess, "read_file", args) == 2          # a real change would have reset it to 0 or 1


def test_a_real_change_still_resets_it():
    args = json.dumps({"filepath": "a.py"})
    mess = convo(step(1, "read_file", {"filepath": "a.py"}, "x"),
                 step(2, "write_file", {"filepath": "b.py", "content": "y"}, "Successfully wrote b.py"),
                 step(3, "read_file", {"filepath": "a.py"}, "x"))
    assert _times_seen(mess, "read_file", args) == 1


def test_the_same_external_call_repeated_is_stopped_like_any_other_call():
    args = json.dumps({"q": "x"})
    steps = [step(i, MCP, {"q": "x"}, EXTERNAL) for i in range(1, MAX_IDENTICAL_CALLS + 1)]
    assert _times_seen(convo(*steps), MCP, args) >= MAX_IDENTICAL_CALLS


def test_an_external_call_after_a_green_test_run_does_not_ask_for_another_run():
    mess = convo(step(1, "run_command", {"command": "pytest"}, TESTS_PASS),
                 step(2, MCP, {"q": "x"}, EXTERNAL))
    assert _needs_verification(mess) is False


def test_a_file_change_after_a_test_run_still_does():
    mess = convo(step(1, "run_command", {"command": "pytest"}, TESTS_PASS),
                 step(2, "write_file", {"filepath": "a.py", "content": "y"}, "Successfully wrote a.py"))
    assert _needs_verification(mess) is True


def test_an_external_call_does_not_make_a_directory_listing_stale():
    assert _listing_is_current(convo(step(1, "list_directory", {}, "a.py"), step(2, MCP, {"q": "x"}, EXTERNAL)))
    assert not _listing_is_current(convo(step(1, "list_directory", {}, "a.py"),
                                         step(2, "write_file", {"filepath": "b.py", "content": "y"}, "Successfully wrote b.py")))
