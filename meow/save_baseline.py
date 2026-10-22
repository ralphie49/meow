"""Save the latest eval run (evals/results/latest.json) as the baseline, without re-running it.

Same steps as `python -m evals.run --save-baseline`: errored cases are left out and
the rest is merged into the existing baseline. Run from the project root.
"""
import sys
from pathlib import Path

from evals import report

RESULTS = Path(__file__).parent / "evals" / "results"

latest = report.load(RESULTS / "latest.json")
if not latest:
    sys.exit(f"No latest.json found in {RESULTS}")

safe, left_out = report.clean_cases(latest)
baseline = report.load(RESULTS / "baseline.json")
data, note = report.merge(baseline, safe)
report.save(RESULTS / "baseline.json", data)

print(f"Baseline saved to {RESULTS / 'baseline.json'}")
if note:
    print(note)
if left_out:
    print(f"NOT saved, because they had errors: {', '.join(left_out)}")