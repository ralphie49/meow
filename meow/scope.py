"""Honour "do not change any other file": once one file was changed, refuse changes to or new files besides it."""
import re

_ONLY_ONE_FILE = re.compile(
    r"\b(?:do not|don't|dont|never)\s+(?:change|modify|edit|touch|create|add|write)\b[^.\n]{0,40}\bany other files?\b",
    re.I)


def forbids_other_files(request):
    return bool(_ONLY_ONE_FILE.search(request or ""))


def _normal(path):
    return str(path).replace("\\", "/").lstrip("./").lower()


def files_changed(mess, edit_tools):
    """Paths of the files whose edit or write already succeeded in this conversation."""
    results = {m.get("tool_call_id"): str(m.get("content", ""))
               for m in mess if m.get("role") == "tool"}
    done = []
    for msg in mess:
        for call in msg.get("tool_calls") or []:
            if call["function"]["name"] not in edit_tools:
                continue
            if not results.get(call["id"], "").startswith("Successfully"):
                continue
            try:
                import json
                path = json.loads(call["function"]["arguments"]).get("filepath", "")
            except (ValueError, AttributeError):
                continue
            if path and _normal(path) not in [_normal(p) for p in done]:
                done.append(path)
    return done


def refusal(path, done):
    return (f"Not applied: the task says not to change any other file, and you already changed {', '.join(done)}. "
            f"Do not change or create {path}. If you have something to report, put it in your reply.")