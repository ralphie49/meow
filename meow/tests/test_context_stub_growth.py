"""Regression tests: shortening must never make the conversation bigger.

Found with `MEOW_CONTEXT_TOKENS=1800`: rename_across_files-1 went from 2361 to 2378 estimated tokens
after "shortening", because a stub (the first N characters plus a ~100 character note) is longer
than the original when the original is only a little bigger than N.
"""
import json

import pytest

from context import (
    ARG_STUB_CHARS,
    LATE_RESULT_STUB_CHARS,
    RESULT_STUB_CHARS,
    _stub_arguments,
    _stub_text,
    estimate_tokens,
    fit_to_budget,
    message_chars,
)


def convo(n_calls, result_size, tool="read_file", args=None):
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    for i in range(n_calls):
        msgs.append({
            "role": "assistant", "content": None,
            "tool_calls": [{"id": f"c{i}", "type": "function",
                            "function": {"name": tool, "arguments": json.dumps(args or {"filepath": "a.py"})}}],
        })
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "x" * result_size})
    return msgs


def total_chars(msgs):
    return sum(message_chars(m) for m in msgs)


# ---------- _stub_text ----------

@pytest.mark.parametrize("size", range(RESULT_STUB_CHARS + 1, RESULT_STUB_CHARS + 200, 10))
def test_stub_text_is_never_longer_than_the_original(size):
    text = "y" * size
    assert len(_stub_text(text, RESULT_STUB_CHARS)) <= len(text)


def test_stub_text_leaves_short_text_alone():
    assert _stub_text("hello", RESULT_STUB_CHARS) == "hello"


def test_stub_text_shortens_big_text():
    text = "z" * 5000
    stub = _stub_text(text, RESULT_STUB_CHARS)
    assert len(stub) < len(text)
    assert stub.startswith("z" * RESULT_STUB_CHARS)
    assert "4700 characters left out" in stub


def test_stub_text_borderline_returns_the_original():
    text = "q" * (RESULT_STUB_CHARS + 60)
    assert _stub_text(text, RESULT_STUB_CHARS) == text


# ---------- _stub_arguments ----------

def test_stub_arguments_keeps_keys_and_valid_json():
    args = json.dumps({"filepath": "a.py", "content": "c" * 5000})
    stub = _stub_arguments(args)
    data = json.loads(stub)
    assert set(data) == {"filepath", "content"}
    assert data["filepath"] == "a.py"
    assert len(stub) < len(args)


@pytest.mark.parametrize("size", range(ARG_STUB_CHARS + 1, ARG_STUB_CHARS + 80, 5))
def test_stub_arguments_never_longer_than_the_original(size):
    args = json.dumps({"filepath": "a.py", "content": "c" * size})
    assert len(_stub_arguments(args)) <= len(args)


def test_stub_arguments_not_json_is_returned_unchanged():
    assert _stub_arguments("{not json") == "{not json"


def test_stub_arguments_non_dict_is_returned_unchanged():
    assert _stub_arguments("[1, 2, 3]") == "[1, 2, 3]"


# ---------- fit_to_budget ----------

@pytest.mark.parametrize("size", range(100, 700, 7))
def test_fit_to_budget_never_grows_the_conversation(size):
    msgs = convo(8, size)
    view, info = fit_to_budget(msgs, 100)
    assert estimate_tokens(view) <= estimate_tokens(msgs)
    assert total_chars(view) <= total_chars(msgs)
    assert info["after"] <= info["before"]


@pytest.mark.parametrize("size", range(RESULT_STUB_CHARS + 1, RESULT_STUB_CHARS + 150, 11))
def test_borderline_results_with_edit_arguments_never_grow(size):
    args = {"filepath": "a.py", "old_text": "o" * (ARG_STUB_CHARS + 10), "new_text": "n" * (ARG_STUB_CHARS + 10)}
    msgs = convo(8, size, tool="edit_file", args=args)
    view, _ = fit_to_budget(msgs, 50)
    assert total_chars(view) <= total_chars(msgs)


def test_conversation_that_already_fits_is_returned_as_is():
    msgs = convo(3, 200)
    view, info = fit_to_budget(msgs, 32000)
    assert view is msgs
    assert info["shortened"] == 0


def test_big_results_are_still_shortened():
    msgs = convo(8, 6000)
    view, info = fit_to_budget(msgs, 2000)
    assert estimate_tokens(view) < estimate_tokens(msgs)
    assert info["shortened"] > 0
    assert info["after"] == estimate_tokens(view)


def test_newest_results_stay_in_full():
    msgs = convo(8, 6000)
    view, _ = fit_to_budget(msgs, 3000)
    tool_msgs = [m for m in view if m["role"] == "tool"]
    assert tool_msgs[-1]["content"] == "x" * 6000


def test_when_nothing_can_shrink_the_original_list_comes_back():
    msgs = convo(8, 120)          # every result is already shorter than any stub
    view, info = fit_to_budget(msgs, 50)
    assert view is msgs
    assert info["after"] == info["before"]
    assert info["shortened"] == 0


def test_tool_call_ids_stay_paired_and_original_is_untouched():
    msgs = convo(8, 6000)
    snapshot = json.dumps(msgs)
    view, _ = fit_to_budget(msgs, 1500)
    assert json.dumps(msgs) == snapshot               # the full conversation is never changed
    asked = [tc["id"] for m in view if m["role"] == "assistant" for tc in m.get("tool_calls") or []]
    answered = [m["tool_call_id"] for m in view if m["role"] == "tool"]
    assert asked == answered
    assert [m["role"] for m in view if m["role"] in ("system", "user")] == ["system", "user"]


def test_late_stub_limit_is_smaller_than_the_normal_one():
    assert LATE_RESULT_STUB_CHARS < RESULT_STUB_CHARS