"""Keeps the conversation sent to the model inside a token budget.

The full conversation (`mess` in the orchestrator) is never changed: the verification gate, the
repeat guard and the approval path all read it. `fit_to_budget` returns a shortened COPY that is
used only for the model call.

Order of shortening, each step only until the conversation fits:
  1. old tool results (file contents, command output, directory listings) -> first few lines
  2. old write_file / edit_file arguments (whole files, old and new text) -> a short stub
  3. the same again, keeping only the latest tool result in full
System and user messages, the shape of tool_calls and the pairing of tool_call_id are never touched,
so the API never sees a tool call without its answer.

A stub is only used when it is shorter than what it replaces. The note added to a stub costs about
100 characters, so shortening a borderline-size message would otherwise make it LONGER. As a last
safeguard, `fit_to_budget` never returns a conversation bigger than the one it was given.
"""
import json

CHARS_PER_TOKEN = 4
KEEP_RECENT = 4          # newest tool results kept in full
RESULT_STUB_CHARS = 300
LATE_RESULT_STUB_CHARS = 120
ARG_STUB_CHARS = 80
BULKY_ARGS = ("content", "old_text", "new_text")


def message_chars(msg):
    chars = len(str(msg.get("content") or ""))
    for tc in msg.get("tool_calls") or []:
        chars += len(tc["function"]["name"]) + len(tc["function"]["arguments"] or "")
    return chars + 16


def estimate_tokens(messages):
    return sum(message_chars(m) for m in messages) // CHARS_PER_TOKEN


def _stub_text(text, limit):
    """First `limit` characters plus a note, or the original text if that would not be shorter."""
    text = str(text)
    if len(text) <= limit:
        return text
    stub = (f"{text[:limit]}\n[... {len(text) - limit} characters left out to save context. "
            "Call the tool again if you need them.]")
    return stub if len(stub) < len(text) else text


def _stub_arguments(arguments):
    """Shorten the bulky fields of a tool call but keep valid JSON with the same keys.
    Returns the original string unless the result is shorter."""
    try:
        data = json.loads(arguments or "{}")
    except ValueError:
        return arguments
    if not isinstance(data, dict):
        return arguments
    changed = False
    for key in BULKY_ARGS:
        value = data.get(key)
        if isinstance(value, str) and len(value) > ARG_STUB_CHARS:
            stub = value[:ARG_STUB_CHARS] + f"... [{len(value) - ARG_STUB_CHARS} characters left out]"
            if len(stub) < len(value):
                data[key] = stub
                changed = True
    if not changed:
        return arguments
    candidate = json.dumps(data)
    return candidate if len(candidate) < len(arguments) else arguments


def fit_to_budget(messages, budget_tokens, keep_recent=KEEP_RECENT):
    """Returns (messages_for_the_model, info). `messages` itself is returned unchanged when it fits,
    or when shortening would not make it any smaller."""
    before = estimate_tokens(messages)
    info = {"before": before, "after": before, "shortened": 0}
    if before <= budget_tokens:
        return messages, info

    view = list(messages)

    def current():
        return estimate_tokens(view)

    def shorten_results(keep, limit):
        tool_idx = [i for i, m in enumerate(view) if m.get("role") == "tool"]
        eligible = tool_idx[:-keep] if keep else tool_idx
        for i in eligible:
            if current() <= budget_tokens:
                return
            text = str(view[i].get("content") or "")
            stub = _stub_text(text, limit)
            if stub != text:
                view[i] = {**view[i], "content": stub}
                info["shortened"] += 1

    def shorten_arguments(keep_last_assistant):
        assistant_idx = [i for i, m in enumerate(view) if m.get("role") == "assistant" and m.get("tool_calls")]
        eligible = assistant_idx[:-keep_last_assistant] if keep_last_assistant else assistant_idx
        for i in eligible:
            if current() <= budget_tokens:
                return
            calls = []
            changed = False
            for tc in view[i]["tool_calls"]:
                stub = _stub_arguments(tc["function"]["arguments"])
                if stub != tc["function"]["arguments"]:
                    changed = True
                    tc = {**tc, "function": {**tc["function"], "arguments": stub}}
                calls.append(tc)
            if changed:
                view[i] = {**view[i], "tool_calls": calls}
                info["shortened"] += 1

    shorten_results(keep_recent, RESULT_STUB_CHARS)
    if current() > budget_tokens:
        shorten_arguments(keep_recent)
    if current() > budget_tokens:
        shorten_results(1, LATE_RESULT_STUB_CHARS)
        shorten_arguments(1)

    after = current()
    if after >= before:
        # nothing could be made smaller: send the original, not a copy that is no better
        return messages, {"before": before, "after": before, "shortened": 0}
    info["after"] = after
    return view, info