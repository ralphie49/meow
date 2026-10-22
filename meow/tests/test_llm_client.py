import json
from types import SimpleNamespace

import llm_client


def chunk(content=None, tool_calls=None, finish=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish)])


def empty_chunk():
    return SimpleNamespace(choices=[])


def tc(index, id=None, name=None, args=None):
    return SimpleNamespace(index=index, id=id,
                           function=SimpleNamespace(name=name, arguments=args))


def run(monkeypatch, chunks):
    def create(**kwargs):
        return iter(chunks)

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm_client, "client", fake_client)
    pieces = list(llm_client.stream_with_tools([{"role": "user", "content": "hi"}]))
    return pieces[:-1], pieces[-1]


def test_text_tokens_are_yielded_then_a_final_summary(monkeypatch):
    tokens, final = run(monkeypatch, [chunk("Hel"), chunk("lo"), chunk(finish="stop")])

    assert tokens == ["Hel", "lo"]
    assert final["__final__"] is True
    assert final["content"] == "Hello"
    assert final["finish_reason"] == "stop"
    assert final["tool_calls"] == {}


def test_tool_call_arguments_split_across_chunks_are_joined(monkeypatch):
    _, final = run(monkeypatch, [
        chunk(tool_calls=[tc(0, id="call_1", name="read_file", args='{"file')]),
        chunk(tool_calls=[tc(0, args='path": "a.txt"}')]),
        chunk(finish="tool_calls"),
    ])

    call = final["tool_calls"][0]
    assert call["id"] == "call_1"
    assert call["name"] == "read_file"
    assert json.loads(call["arguments"]) == {"filepath": "a.txt"}
    assert final["finish_reason"] == "tool_calls"


def test_parallel_tool_calls_are_kept_separate_by_index(monkeypatch):
    _, final = run(monkeypatch, [
        chunk(tool_calls=[tc(0, id="call_1", name="read_file", args='{"filepath": "a.txt"}')]),
        chunk(tool_calls=[tc(1, id="call_2", name="run_command", args='{"command": "pytest"}')]),
        chunk(finish="tool_calls"),
    ])

    assert set(final["tool_calls"]) == {0, 1}
    assert final["tool_calls"][0]["name"] == "read_file"
    assert final["tool_calls"][1]["name"] == "run_command"
    assert final["tool_calls"][1]["arguments"] == '{"command": "pytest"}'


def test_chunks_without_choices_are_ignored(monkeypatch):
    tokens, final = run(monkeypatch, [empty_chunk(), chunk("ok"), empty_chunk(), chunk(finish="stop")])

    assert tokens == ["ok"]
    assert final["content"] == "ok"


def test_text_and_tool_call_in_the_same_turn_are_both_kept(monkeypatch):
    tokens, final = run(monkeypatch, [
        chunk("Let me look. "),
        chunk(tool_calls=[tc(0, id="call_1", name="list_directory", args="{}")]),
        chunk(finish="tool_calls"),
    ])

    assert tokens == ["Let me look. "]
    assert final["content"] == "Let me look. "
    assert final["tool_calls"][0]["name"] == "list_directory"


def test_tool_call_with_no_arguments_has_empty_string(monkeypatch):
    _, final = run(monkeypatch, [
        chunk(tool_calls=[tc(0, id="call_1", name="list_directory", args=None)]),
        chunk(finish="tool_calls"),
    ])

    assert final["tool_calls"][0]["arguments"] == ""