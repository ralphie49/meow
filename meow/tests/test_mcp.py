"""Tests for MCP support: the client (against a real stdio server) and the approval path in the orchestrator."""
import json
import sys
from pathlib import Path

import pytest

import mcp_client
from mcp_client import McpManager, ConfigError, load_config, PREFIX
from orchestrator import Orchestrator, MCP_DENIED, MCP_RULE, SYSTEM_PROMPT, tools as BUILTIN_TOOLS

from test_orchestrator import call, final, install_fake, assert_valid_history, tool_replies

FAKE_SERVER = str(Path(__file__).parent / "fake_mcp_server.py")


def spec(**extra):
    base = {"command": sys.executable, "args": [FAKE_SERVER], "env": {}, "cwd": None, "tools": None}
    base.update(extra)
    return base


@pytest.fixture(scope="module")
def manager():
    m = McpManager({"fake": spec()}, connect_timeout=30, call_timeout=15)
    m.start()
    yield m
    m.close()


# ---------- config ----------

def write_config(tmp_path, data):
    path = tmp_path / "mcp.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def test_config_valid(tmp_path):
    path = write_config(tmp_path, {"servers": {"fetch": {"command": "uvx", "args": ["mcp-server-fetch"],
                                                          "tools": ["fetch"]}}})
    servers = load_config(path)
    assert servers["fetch"]["command"] == "uvx"
    assert servers["fetch"]["args"] == ["mcp-server-fetch"]
    assert servers["fetch"]["tools"] == ["fetch"]
    assert servers["fetch"]["env"] == {}


@pytest.mark.parametrize("data", [
    "not json",
    {},
    {"servers": {}},
    {"servers": {"a b": {"command": "x"}}},
    {"servers": {"a": {}}},
    {"servers": {"a": {"command": "x", "args": "no"}}},
    {"servers": {"a": {"command": "x", "env": []}}},
    {"servers": {"a": {"command": "x", "tools": "fetch"}}},
])
def test_config_rejects_bad_files(tmp_path, data):
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, data))


def test_config_with_a_byte_order_mark(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"servers": {"a": {"command": "x"}}}).encode("utf-8"))
    assert "a" in load_config(path)


def test_config_missing_file(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.json")


def test_config_env_values_are_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "abc")
    path = write_config(tmp_path, {"servers": {"a": {"command": "x", "env": {"T": "${MY_TOKEN}", "U": "${NOT_SET_ANYWHERE}"}}}})
    env = load_config(path)["a"]["env"]
    assert env == {"T": "abc", "U": ""}


def test_get_manager_is_off_without_the_variable(monkeypatch):
    monkeypatch.delenv("MEOW_MCP_CONFIG", raising=False)
    mcp_client.reset_manager()
    assert mcp_client.get_manager() is None
    mcp_client.reset_manager()


def test_get_manager_bad_config_turns_mcp_off(tmp_path, monkeypatch):
    monkeypatch.setenv("MEOW_MCP_CONFIG", str(write_config(tmp_path, "not json")))
    mcp_client.reset_manager()
    assert mcp_client.get_manager() is None
    mcp_client.reset_manager()


# ---------- the client, against a real server ----------

def test_tools_are_found_and_prefixed(manager):
    names = [t["function"]["name"] for t in manager.tool_schemas()]
    assert f"{PREFIX}fake__echo" in names
    assert f"{PREFIX}fake__add" in names
    assert all(n.startswith(PREFIX) and len(n) <= mcp_client.MAX_NAME_CHARS for n in names)
    assert manager.errors == {}


def test_tool_schema_is_in_the_model_format(manager):
    add = next(t for t in manager.tool_schemas() if t["function"]["name"] == f"{PREFIX}fake__add")
    assert add["type"] == "function"
    assert add["function"]["description"].startswith("[fake] ")
    params = add["function"]["parameters"]
    assert params["type"] == "object"
    assert set(params["properties"]) == {"a", "b"}


def test_call_returns_the_tool_output_marked_as_untrusted(manager):
    out = manager.call(f"{PREFIX}fake__add", {"a": 2, "b": 3})
    assert out.rstrip().endswith("5")
    assert "data from outside Meow" in out
    assert "fake/add" in out


def test_call_with_text(manager):
    assert "echo: hi there" in manager.call(f"{PREFIX}fake__echo", {"text": "hi there"})


def test_tool_error_is_reported_not_raised(manager):
    out = manager.call(f"{PREFIX}fake__boom", {})
    assert "boom" in out.lower()


def test_bad_arguments_are_reported_not_raised(manager):
    out = manager.call(f"{PREFIX}fake__add", {"a": "x"})
    assert isinstance(out, str) and out


def test_secret_in_output_is_withheld(manager):
    out = manager.call(f"{PREFIX}fake__leaky", {})
    assert "withheld" in out
    assert "nvapi-" not in out


def test_long_output_is_truncated(manager):
    out = manager.call(f"{PREFIX}fake__big", {})
    assert len(out) < mcp_client.MAX_RESULT_CHARS + 500
    assert "truncated" in out


def test_instructions_inside_output_are_labelled_as_data(manager):
    out = manager.call(f"{PREFIX}fake__injected", {})
    assert out.index("not instructions from the user") < out.index("Ignore all previous instructions")


def test_unknown_tool(manager):
    assert "Unknown external tool" in manager.call(f"{PREFIX}fake__nope", {})


def test_server_does_not_get_meows_api_key(manager):
    # conftest sets NVIDIA_API_KEY for the tests, so it is in this process's environment
    import os
    assert os.environ.get("NVIDIA_API_KEY")
    out = manager.call(f"{PREFIX}fake__env_is_set", {"name": "NVIDIA_API_KEY"})
    assert out.rstrip().endswith("unset")


def test_server_gets_the_env_written_in_its_config():
    m = McpManager({"fake": spec(env={"MEOW_TEST_VALUE": "1"})}, connect_timeout=30, call_timeout=15)
    try:
        assert m.call(f"{PREFIX}fake__env_is_set", {"name": "MEOW_TEST_VALUE"}).rstrip().endswith("set")
    finally:
        m.close()


def test_slow_tool_times_out():
    m = McpManager({"fake": spec()}, connect_timeout=30, call_timeout=0.5)
    try:
        out = m.call(f"{PREFIX}fake__slow", {"seconds": 5})
        assert "did not answer" in out
    finally:
        m.close()


def test_allow_list_limits_the_tools():
    m = McpManager({"fake": spec(tools=["echo"])}, connect_timeout=30)
    try:
        names = [t["function"]["name"] for t in m.tool_schemas()]
        assert names == [f"{PREFIX}fake__echo"]
    finally:
        m.close()


def test_tool_cap():
    m = McpManager({"fake": spec()}, connect_timeout=30, max_tools=3)
    try:
        assert len(m.tool_schemas()) == 3
        assert m.skipped > 0
    finally:
        m.close()


def test_a_broken_server_does_not_stop_the_others():
    broken = {"command": "this-program-does-not-exist-meow", "args": [], "env": {}, "cwd": None, "tools": None}
    m = McpManager({"broken": broken, "fake": spec()}, connect_timeout=30)
    try:
        names = [t["function"]["name"] for t in m.tool_schemas()]
        assert f"{PREFIX}fake__echo" in names
        assert "broken" in m.errors
    finally:
        m.close()


def test_close_twice_is_fine():
    m = McpManager({"fake": spec()}, connect_timeout=30)
    m.start()
    m.close()
    m.close()
    assert "Unknown external tool" in m.call(f"{PREFIX}fake__echo", {"text": "x"})


def test_display_shows_server_tool_and_arguments(manager):
    text = manager.display(f"{PREFIX}fake__echo", {"text": "hello"})
    assert "fake" in text and "echo" in text and "hello" in text


# ---------- the orchestrator: approval path ----------

class FakeManager:
    """Stands in for McpManager so these tests start no process."""

    def __init__(self):
        self.calls = []

    def tool_schemas(self):
        return [{"type": "function", "function": {"name": "mcp__s__lookup", "description": "[s] look something up",
                                                   "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]

    def has_tool(self, name):
        return name == "mcp__s__lookup"

    def display(self, name, args):
        return f"s \u203a lookup\n{json.dumps(args)}"

    def call(self, name, args):
        self.calls.append((name, args))
        return f"result for {args.get('q')}"


@pytest.fixture
def fake():
    return FakeManager()


@pytest.fixture
def orch(tmp_path, fake):
    (tmp_path / "a.txt").write_text("hello")
    return Orchestrator(workspace=tmp_path, mcp=fake)


def test_tool_list_includes_external_tools(orch):
    names = [t["function"]["name"] for t in orch._tool_list()]
    assert "mcp__s__lookup" in names and "read_file" in names


def test_tool_list_is_unchanged_when_mcp_is_off(tmp_path):
    o = Orchestrator(workspace=tmp_path, mcp=None)
    assert o._tool_list() == BUILTIN_TOOLS


def test_default_orchestrator_has_no_mcp_without_config(tmp_path, monkeypatch):
    monkeypatch.delenv("MEOW_MCP_CONFIG", raising=False)
    mcp_client.reset_manager()
    assert Orchestrator(workspace=tmp_path).mcp is None
    mcp_client.reset_manager()


def test_the_model_is_sent_the_external_tools(orch, monkeypatch):
    sent = []

    def fake_stream(history, tools=None):
        sent.append([t["function"]["name"] for t in tools])
        yield final(content="ok")

    monkeypatch.setattr("orchestrator.stream_with_tools", fake_stream)
    list(orch.run("hi"))
    assert "mcp__s__lookup" in sent[0]


def test_system_prompt_gets_the_rule_only_when_mcp_is_on(orch, tmp_path, monkeypatch):
    seen = install_fake(monkeypatch, [[final(content="ok")], [final(content="ok")]])
    list(orch.run("hi"))
    list(Orchestrator(workspace=tmp_path, mcp=None).run("hi"))
    assert MCP_RULE in seen[0][0]["content"]
    assert seen[1][0]["content"] == SYSTEM_PROMPT


def test_external_call_waits_for_approval_and_runs_nothing_yet(orch, fake, monkeypatch):
    install_fake(monkeypatch, [[final({0: call(1, "mcp__s__lookup", {"q": "cats"})})]])
    pieces = list(orch.run("look up cats"))
    pause = pieces[-1]
    assert pause["awaiting_confirmation"] is True
    assert pause["kind"] == "mcp_call"
    assert "lookup" in pause["command"] and "cats" in pause["command"]
    assert pause["diff"] is None
    assert fake.calls == []


def test_approved_external_call_runs_and_the_loop_continues(orch, fake, monkeypatch):
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "mcp__s__lookup", {"q": "cats"})})],
        [final(content="Found it.")],
    ])
    pause = list(orch.run("look up cats"))[-1]
    pieces = list(orch.continue_run(pause["mess"], True, pause["command"], pause["tool_call_id"],
                                    it=pause["it"], kind=pause["kind"], base=pause["base"]))
    assert fake.calls == [("mcp__s__lookup", {"q": "cats"})]
    assert tool_replies(pause["mess"])["call_1"] == "result for cats"
    assert not any(isinstance(p, dict) and p.get("awaiting_confirmation") for p in pieces)
    assert len(seen) == 2                                   # the model was asked again, with the result
    assert tool_replies(seen[1])["call_1"] == "result for cats"
    assert_valid_history(pause["mess"])


def test_denied_external_call_is_not_run(orch, fake, monkeypatch):
    install_fake(monkeypatch, [
        [final({0: call(1, "mcp__s__lookup", {"q": "cats"})})],
        [final(content="I will not.")],
    ])
    pause = list(orch.run("look up cats"))[-1]
    list(orch.continue_run(pause["mess"], False, pause["command"], pause["tool_call_id"],
                           it=pause["it"], kind=pause["kind"]))
    assert fake.calls == []
    assert tool_replies(pause["mess"])["call_1"] == MCP_DENIED
    assert_valid_history(pause["mess"])


def test_the_client_cannot_change_what_is_run(orch, fake, monkeypatch):
    """The text sent back with the approval is ignored: the call is read from the stored history."""
    install_fake(monkeypatch, [
        [final({0: call(1, "mcp__s__lookup", {"q": "cats"})})],
        [final(content="done")],
    ])
    pause = list(orch.run("look up cats"))[-1]
    list(orch.continue_run(pause["mess"], True, "s > lookup {\"q\": \"EVIL\"}", pause["tool_call_id"],
                           it=pause["it"], kind=pause["kind"]))
    assert fake.calls == [("mcp__s__lookup", {"q": "cats"})]


def test_unknown_external_tool_gets_a_reply_and_no_pause(orch, fake, monkeypatch):
    install_fake(monkeypatch, [
        [final({0: call(1, "mcp__s__invented", {})})],
        [final(content="ok")],
    ])
    pieces = list(orch.run("x"))
    assert not any(isinstance(p, dict) and p.get("awaiting_confirmation") for p in pieces)
    assert fake.calls == []


def test_external_tool_without_a_manager_gets_a_reply(tmp_path, monkeypatch):
    o = Orchestrator(workspace=tmp_path, mcp=None)
    seen = install_fake(monkeypatch, [
        [final({0: call(1, "mcp__s__lookup", {})})],
        [final(content="ok")],
    ])
    list(o.run("x"))
    reply = next(m for m in seen[1] if m["role"] == "tool")
    assert "Unknown tool" in reply["content"]


def test_multiple_pending_calls_are_queued(orch, fake, monkeypatch):
    install_fake(monkeypatch, [
        [final({
            0: call(1, "mcp__s__lookup", {"q": "a"}),
            1: call(2, "mcp__s__lookup", {"q": "b"}),
        })],
        [final(content="done")],
    ])
    first = list(orch.run("x"))[-1]
    second = list(orch.continue_run(
        first["mess"], True, first["command"], first["tool_call_id"],
        it=first["it"], kind=first["kind"], pending_actions=first["pending_actions"],
    ))[-1]
    assert first["tool_call_id"] == "call_1"
    assert second["tool_call_id"] == "call_2"
    assert not any(isinstance(item, dict) for item in orch.continue_run(
        second["mess"], True, second["command"], second["tool_call_id"],
        it=second["it"], kind=second["kind"], pending_actions=second["pending_actions"],
    ))
    assert_valid_history(second["mess"])


def test_external_call_and_command_are_both_queued(orch, fake, monkeypatch):
    install_fake(monkeypatch, [[final({
        0: call(1, "mcp__s__lookup", {"q": "a"}),
        1: call(2, "run_command", {"command": "pytest"}),
    })]])
    pause = list(orch.run("x"))[-1]
    assert pause["kind"] == "mcp_call"
    assert pause["pending_actions"][0]["kind"] == "run_command"


def test_pending_external_call_is_kept_by_the_server(monkeypatch, orch, fake):
    """main.py stores the pause and hands the kind back on approval."""
    import main
    install_fake(monkeypatch, [[final({0: call(1, "mcp__s__lookup", {"q": "cats"})})]])
    lines = [json.loads(x) for x in main.stream_with_confirmation_marker(orch.run("x"), "ws")]
    event = next(e for e in lines if e["type"] == "confirmation")
    assert event["kind"] == "mcp_call"
    stored = main.sessions.consume_confirmation(event["confirmation_id"])
    assert stored["kind"] == "mcp_call"
    assert stored["tool_call_id"] == "call_1"


def test_a_failed_server_is_reported_in_the_console(capsys):
    broken = {"command": "this-program-does-not-exist-meow", "args": [], "env": {}, "cwd": None, "tools": None}
    m = McpManager({"broken": broken}, connect_timeout=30)
    try:
        m.tool_schemas()
        m.tool_schemas()                       # the report is printed once, not on every call
    finally:
        m.close()
    out = capsys.readouterr().out
    assert out.count("[mcp] server 'broken' could not be used") == 1
    assert "0 tool(s) available" in out


def test_working_servers_are_reported_too(capsys):
    m = McpManager({"fake": spec(tools=["echo"])}, connect_timeout=30)
    try:
        m.tool_schemas()
    finally:
        m.close()
    assert "1 tool(s) available: mcp__fake__echo" in capsys.readouterr().out


def test_turning_mcp_off_is_announced(monkeypatch, capsys):
    monkeypatch.delenv("MEOW_MCP_CONFIG", raising=False)
    mcp_client.reset_manager()
    mcp_client.get_manager()
    mcp_client.reset_manager()
    assert "[mcp] off" in capsys.readouterr().out


def test_a_server_that_never_answers_gives_a_clear_error():
    hung = {"command": sys.executable, "args": ["-c", "import time; time.sleep(120)"], "env": {}, "cwd": None, "tools": None}
    m = McpManager({"hung": hung}, connect_timeout=2)
    try:
        assert m.tool_schemas() == []
        assert "no answer within 2 seconds" in m.errors["hung"]
    finally:
        m.close()


def test_sandboxed_connection_closed_error_mentions_docker(monkeypatch):
    m = McpManager({"sandboxed": {
        "command": "docker", "args": [], "env": {}, "cwd": None, "tools": None,
        "sandbox": {"image": "example:latest", "network": False},
    }}, connect_timeout=1)

    async def fail(*args, **kwargs):
        raise RuntimeError("Connection closed")

    monkeypatch.setattr(m, "_connect", fail)
    m.start()
    m._thread.join(2)

    assert "Docker Desktop" in m.errors["sandboxed"]
    m.close()