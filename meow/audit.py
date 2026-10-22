"""Optional audit log of what the safety policy decided.

Set MEOW_AUDIT_LOG to a file path and every refusal and every warning is appended to it as one JSON
line. Without the variable nothing is written. The log answers "did anything steer the agent, and what
did Meow do about it?" after the fact. A secret is never written: the target is checked against every secret pattern, and the orchestrator logs only
the SHAPE of an external call's arguments (names and lengths, never their text). A logging failure never stops the agent.
"""
import json
import os
import time

from guardrails import find_outgoing_secrets, find_secret

MAX_TARGET = 200


def record(event, tool, target="", **extra):
    path = os.getenv("MEOW_AUDIT_LOG")
    if not path:
        return
    target = str(target)
    if find_secret(target) or find_outgoing_secrets(target):
        target = "[redacted: looks like a secret]"
    line = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, "tool": tool,
            "target": target[:MAX_TARGET], **extra}
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"[audit] could not write {path}: {e}", flush=True)
