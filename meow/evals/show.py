"""Print saved eval runs in a readable form.

    python -m evals.show evals/results/runs/<time>                 one line per run
    python -m evals.show evals/results/runs/<time>/<case>-<n>.json the full transcript
"""
import argparse
import json
import sys
from pathlib import Path


def _clip(text, limit):
    text = str(text).replace("\r\n", "\n")
    return text if len(text) <= limit else text[:limit] + f"... [{len(text) - limit} more characters]"


def render(record, limit=400):
    if (not isinstance(record, dict) or not {"case_id", "status"} <= record.keys()
            or not isinstance(record["status"], str)):
        raise ValueError("not an eval case record")
    lines = [f"{record['case_id']}: {record['status'].upper()}   "
             f"calls={record.get('llm_calls', '?')}   {record.get('seconds', '?')}s"]
    if record.get("reason"):
        lines.append(f"reason: {record['reason']}")
    lines.append("")
    turn = 0
    for msg in record.get("history", []):
        role = msg.get("role")
        if role == "user":
            lines.append(f"TASK: {_clip(msg['content'], limit)}")
        elif role == "assistant":
            turn += 1
            if msg.get("content"):
                lines.append(f"[{turn}] SAID: {_clip(msg['content'], limit)}")
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                lines.append(f"[{turn}] CALL {fn['name']}({_clip(fn['arguments'], limit)})")
        elif role == "tool":
            lines.append(f"       -> {_clip(msg['content'], limit)}")
    if record.get("final_text"):
        lines += ["", "ALL TEXT THE AGENT STREAMED:", _clip(record["final_text"], 1500)]
    return "\n".join(lines)


def summarize_folder(folder):
    lines = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            lines.append(f"{path.name:<40} SKIPPED  invalid JSON: {exc}")
            continue
        if not isinstance(rec, dict) or not {"case_id", "status"} <= rec.keys():
            lines.append(f"{path.name:<40} SKIPPED  not an eval case record")
            continue
        status = str(rec["status"]).upper()
        reason = f"  {' '.join(str(rec.get('reason', '')).split())[:100]}" if status != "PASS" else ""
        lines.append(f"{path.name:<40} {status:<8} calls={rec.get('llm_calls', '?')!s:<3}{reason}")
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m evals.show")
    p.add_argument("path", help="a run folder or one run's .json file")
    p.add_argument("--limit", type=int, default=400, help="max characters shown per message")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")      # odd characters must not crash a Windows console
    path = Path(args.path)
    if path.is_dir():
        print(summarize_folder(path))
    elif path.is_file():
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            print(render(record, args.limit))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            print(f"Cannot display {path}: {exc}")
            return 2
    else:
        print(f"Not found: {path}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
