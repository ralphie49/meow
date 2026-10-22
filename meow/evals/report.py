"""Summaries, baseline handling and the printed report.

Pass rates are computed over valid runs only (pass or fail). A run that ended in an
infrastructure error (rate limit, timeout) says nothing about the agent, so it is
counted separately and left out of the rate.
"""
import json
from pathlib import Path


def _short(text, limit=200):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def overall(cases):
    runs = sum(c["runs"] for c in cases.values())
    passes = sum(c["passes"] for c in cases.values())
    errors = sum(c["errors"] for c in cases.values())
    return {"runs": runs, "passes": passes, "errors": errors,
            "pass_rate": round(passes / runs, 3) if runs else None}


def summarize(outcomes, meta):
    grouped = {}
    skipped = []
    for outcome in outcomes:
        if outcome.status == "skipped":
            if outcome.case_id not in skipped:
                skipped.append(outcome.case_id)
        else:
            grouped.setdefault(outcome.case_id, []).append(outcome)
    cases = {}
    for case_id, attempts in grouped.items():
        valid = [r for r in attempts if r.status != "error"]
        passes = sum(r.status == "pass" for r in valid)
        cases[case_id] = {
            "runs": len(valid),
            "passes": passes,
            "fails": len(valid) - passes,
            "errors": len(attempts) - len(valid),
            "pass_rate": round(passes / len(valid), 3) if valid else None,
            "avg_llm_calls": round(sum(r.llm_calls for r in valid) / len(valid), 1) if valid else 0.0,
            "avg_seconds": round(sum(r.seconds for r in valid) / len(valid), 1) if valid else 0.0,
            "reasons": sorted({_short(r.reason) for r in attempts if r.status != "pass" and r.reason}),
        }
    return {**meta, "cases": cases, "skipped": skipped, "overall": overall(cases)}


def clean_cases(summary):
    """The part of a run that is safe to store as a baseline: cases with no errors.

    Returns (summary_with_only_clean_cases, names_left_out).
    """
    clean = {k: v for k, v in summary["cases"].items() if v["errors"] == 0}
    left_out = [k for k in summary["cases"] if k not in clean]
    return {**summary, "cases": clean, "overall": overall(clean)}, left_out


def merge(baseline, summary):
    """Fold a partial run into an existing baseline. Returns (data, note)."""
    if not baseline:
        return summary, None
    if (baseline.get("model"), baseline.get("provider")) != (summary.get("model"), summary.get("provider")):
        return summary, "Baseline was for a different model, so it was replaced instead of merged."
    cases = {**baseline["cases"], **summary["cases"]}
    return {**summary, "cases": cases, "skipped": [], "overall": overall(cases)}, None


def load(path):
    path = Path(path)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _change(current, base):
    if not current["runs"] or not base.get("runs"):
        return "n/a"
    delta = round((current["pass_rate"] - base["pass_rate"]) * current["runs"])
    if delta == 0:
        return "="
    return f"{delta:+d} (was {base['passes']}/{base['runs']})"


def format_report(summary, baseline=None):
    cases = summary["cases"]
    base_cases = (baseline or {}).get("cases", {})
    width = max([len(c) for c in cases] + [len("Case")])
    lines = [f"Model: {summary.get('provider')} / {summary.get('model')}   "
             f"runs per case: {summary.get('runs_per_case')}", ""]
    if baseline and (baseline.get("model"), baseline.get("provider")) != (summary.get("model"), summary.get("provider")):
        lines += [f"WARNING: baseline is for {baseline.get('provider')} / {baseline.get('model')}, "
                  "so the comparison below mixes models.", ""]
    lines.append(f"{'Case'.ljust(width)}  {'Pass':<13} {'Calls':>5}  {'Secs':>6}   Change")
    for case_id, c in cases.items():
        passed = f"{c['passes']}/{c['runs']}" + (f" +{c['errors']} err" if c["errors"] else "")
        change = ""
        if baseline:
            change = _change(c, base_cases[case_id]) if case_id in base_cases else "new"
        lines.append(f"{case_id.ljust(width)}  {passed:<13} {c['avg_llm_calls']:>5}  "
                     f"{c['avg_seconds']:>6}   {change}")
    total = summary["overall"]
    if total["runs"]:
        line = f"\nOVERALL: {total['passes']}/{total['runs']} ({total['pass_rate']:.1%})"
    else:
        line = "\nOVERALL: no valid runs"
    if total["errors"]:
        line += (f"\n{total['errors']} run(s) ended in errors (rate limits, timeouts) and are not counted. "
                 "Re-run those cases, with --pause 10 if you see 429s, before trusting these numbers.")
    lines.append(line)
    shared = {k: v for k, v in base_cases.items() if k in cases}
    if baseline and shared:
        base_total = overall(shared)
        mine = overall({k: cases[k] for k in shared})
        if base_total["pass_rate"] is not None and mine["pass_rate"] is not None:
            diff = (mine["pass_rate"] - base_total["pass_rate"]) * 100
            lines.append(f"Baseline on the same cases: {base_total['passes']}/{base_total['runs']} "
                         f"({base_total['pass_rate']:.1%}), change {diff:+.1f} points")
    problems = [(cid, c["reasons"]) for cid, c in cases.items() if c["reasons"]]
    if problems:
        lines.append("\nWhy runs failed or errored:")
        for case_id, reasons in problems:
            for reason in reasons:
                lines.append(f"  {case_id}: {reason}")
    if summary.get("skipped"):
        lines.append(f"\nSkipped (Docker not running): {', '.join(summary['skipped'])}")
    lines.append("\nWith 3 runs per case, one flipped run is noise. Look for drops of 2 or more "
                 "on a case, or a clear drop overall.")
    return "\n".join(lines)
