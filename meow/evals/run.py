"""Run the Meow evals.

    python -m evals.run                      all cases, 3 runs each
    python -m evals.run --cases create_file fix_bug_keep_tests --runs 1
    python -m evals.run --no-docker          skip cases that need Docker
    python -m evals.run --save-baseline      store this run as the baseline
    python -m evals.run --list               show the available cases

These call the real model, so each run costs API calls and takes a while.
"""
import argparse
import datetime
import sys
import time
from pathlib import Path

import config

RESULTS = Path(__file__).parent / "results"


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="python -m evals.run", description="Run the Meow evals")
    p.add_argument("--cases", nargs="*", metavar="ID", help="only these case ids")
    p.add_argument("--runs", type=int, default=3, help="runs per case (default 3)")
    p.add_argument("--no-docker", action="store_true", help="skip cases that need Docker")
    p.add_argument("--save-baseline", action="store_true", help="save this run as the baseline")
    p.add_argument("--list", action="store_true", help="list cases and exit")
    p.add_argument("--retries", type=int, default=2,
                   help="re-run a run that hit a rate limit or timeout this many times (default 2)")
    p.add_argument("--backoff", type=int, default=60,
                   help="base wait before a retry; the wait is this times the attempt number (default 60)")
    p.add_argument("--pause", type=int, default=0,
                   help="seconds to wait between runs, to stay under rate limits (try 5-10)")
    p.add_argument("--verbose", action="store_true", help="print the tools used in every run")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if not config.API_KEY:
        print(f"No API key for provider '{config.PROVIDER}'. Put it in your .env file "
              "(for example NVIDIA_API_KEY=...) and try again.")
        return 2
    from evals import report, runner      # imported late: they need the API key to load

    try:
        cases = runner.load_cases(only=args.cases)
    except ValueError as exc:
        print(exc)
        return 2
    if args.list:
        for c in cases:
            print(f"{c.id:<30} {'[docker] ' if c.needs_docker else '         '}{c.description}")
        return 0
    if args.no_docker:
        cases = [c for c in cases if not c.needs_docker]
    if not cases:
        print("No cases to run.")
        return 2

    run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    runs_dir = RESULTS / "runs" / run_id
    total = len(cases) * args.runs
    print(f"{config.PROVIDER} / {config.MODEL}: {len(cases)} cases x {args.runs} runs = up to {total} runs")
    print(f"Transcripts: {runs_dir}\n")

    outcomes = []
    done = 0
    try:
        for case in cases:
            for n in range(1, args.runs + 1):
                done += 1
                if args.pause and done > 1:
                    time.sleep(args.pause)

                def announce(failed, attempt, wait):
                    print(f"    {' '.join(failed.reason.split())[:100]}")
                    print(f"    waiting {wait}s, then retry {attempt} of {args.retries}")

                outcome = runner.run_case_with_retries(case, retries=args.retries,
                                                       backoff=args.backoff, on_retry=announce)
                outcomes.append(outcome)
                label = f"[{done:>{len(str(total))}}/{total}] {case.id} run {n}"
                if outcome.status == "skipped":
                    print(f"{label}: SKIPPED ({outcome.reason})")
                    done += args.runs - n
                    break
                detail = f"calls={outcome.llm_calls} {outcome.seconds}s"
                if outcome.attempts > 1:
                    detail += f" attempts={outcome.attempts}"
                if outcome.status != "pass":
                    detail += f" - {' '.join(outcome.reason.split())[:160]}"
                print(f"{label}: {outcome.status.upper()} ({detail})")
                if args.verbose:
                    print(f"    tools: {', '.join(outcome.tools) or '(none)'}")
                report.save(runs_dir / f"{case.id}-{n}.json", outcome.__dict__)
    except KeyboardInterrupt:
        print("\nInterrupted. Reporting the runs that finished.")

    if not outcomes:
        return 1
    meta = {"created": datetime.datetime.now().isoformat(timespec="seconds"),
            "provider": config.PROVIDER, "model": config.MODEL, "runs_per_case": args.runs}
    summary = report.summarize(outcomes, meta)
    report.save(RESULTS / "latest.json", summary)
    baseline = report.load(RESULTS / "baseline.json")
    print("\n" + report.format_report(summary, baseline))
    if args.save_baseline:
        safe, left_out = report.clean_cases(summary)
        data, note = report.merge(baseline, safe)
        report.save(RESULTS / "baseline.json", data)
        print(f"\nBaseline saved to {RESULTS / 'baseline.json'}" + (f"\n{note}" if note else ""))
        if left_out:
            print(f"NOT saved, because they had errors: {', '.join(left_out)}")
            print(f"Re-run just those: python -m evals.run --cases {' '.join(left_out)} --save-baseline --pause 10")
    return 0


if __name__ == "__main__":
    sys.exit(main())
