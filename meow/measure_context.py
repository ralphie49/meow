"""Estimate the largest conversation size (in tokens) of each eval run.

Usage, from the project root:
    python measure_context.py evals\\results\\runs\\<run-folder> [budget]

The saved transcript holds the full conversation, which only ever grows, so its final size is the
peak the model was sent before compaction. `budget` defaults to the real setting (MEOW_CONTEXT_TOKENS).
"""
import json
import sys
from pathlib import Path

import config
from context import estimate_tokens, fit_to_budget


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1])
    budget = int(sys.argv[2]) if len(sys.argv) > 2 else config.CONTEXT_TOKENS
    rows = []
    for path in sorted(folder.rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        history = data.get("history") if isinstance(data, dict) else None
        if not isinstance(history, list) or not history:
            continue
        peak = estimate_tokens(history)
        _, info = fit_to_budget(history, budget)
        rows.append((peak, info["after"], path.name))
    if not rows:
        sys.exit(f"No transcripts with a history found in {folder}")
    rows.sort(reverse=True)
    print(f"budget: {budget} tokens\n")
    print(f"{'peak':>8} {'after':>8}  run")
    for peak, after, name in rows:
        mark = "  <- over budget" if peak > budget else ""
        print(f"{peak:>8} {after:>8}  {name}{mark}")
    print(f"\nlargest: {rows[0][0]} tokens ({rows[0][0] * 100 // budget}% of the budget)")


if __name__ == "__main__":
    main()