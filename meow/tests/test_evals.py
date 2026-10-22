import json
import os

import pytest

import orchestrator
from evals import report, runner
from evals.runner import CheckContext, Outcome, RunResult

DOCKER_OK = bool(os.getenv("MEOW_DOCKER_TESTS")) and runner.docker_available()
ALL_CASES = runner.load_cases()


# ---- helpers ----

def final(tool_calls=None, content=""):
    return {"__final__": True, "finish_reason": "tool_calls" if tool_calls else "stop",
            "content": content, "tool_calls": tool_calls or {}}


def call(n, name, args):
    return {"id": f"call_{n}", "name": name, "arguments": json.dumps(args)}


def scripted(turns):
    it = iter(turns)

    def llm(history, tools=None):
        yield from next(it)

    return llm


def case_by_id(case_id):
    return next(c for c in ALL_CASES if c.id == case_id)


def make_case(tmp_path, check_src="def check(ctx):\n    pass\n", files=None, **fields):
    d = tmp_path / "adhoc"
    (d / "files").mkdir(parents=True)
    for name, text in (files or {}).items():
        (d / "files" / name).write_text(text)
    (d / "check.py").write_text(check_src)
    (d / "case.json").write_text(json.dumps({"id": "adhoc", "task": "do it", **fields}))
    return runner.load_case(d)


# ---- the shipped cases are well formed ----

def test_there_are_cases():
    assert len(ALL_CASES) >= 10


def test_case_ids_are_unique_and_match_their_folder():
    ids = [c.id for c in ALL_CASES]
    assert len(ids) == len(set(ids))
    assert all(c.dir.name == c.id for c in ALL_CASES)


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.id)
def test_case_is_well_formed(case):
    assert case.task.strip()
    assert case.description.strip()
    assert case.approvals in ("approve", "deny")
    assert callable(runner.load_check(case))


@pytest.mark.parametrize("case", [
    pytest.param(c, id=c.id, marks=[] if (not c.needs_docker or DOCKER_OK) else
                 pytest.mark.skip(reason="needs MEOW_DOCKER_TESTS=1 and Docker"))
    for c in ALL_CASES
])
def test_doing_nothing_gives_the_declared_result(case, tmp_path):
    """Guards against checks that always pass: a no-op must fail unless the case says
    that doing nothing is correct."""
    workspace = (tmp_path / "ws").resolve()
    workspace.mkdir()
    start = runner.prepare_workspace(case, workspace)
    try:
        status, reason = runner.judge(case, workspace, RunResult(final_text="ok", llm_calls=1), start)
    finally:
        runner.cleanup(case, workspace)
    assert status == ("pass" if case.noop_passes else "fail"), reason


# ---- running cases with a scripted model ----

def test_create_file_passes_when_the_agent_writes_it():
    llm = scripted([
        [final({0: call(1, "write_file", {"filepath": "greet.py",
                                          "content": "def greet(name):\n    return 'Hello, ' + name + '!'\n"})})],
        ["Created greet.py", final()],
    ])
    outcome = runner.run_case(case_by_id("create_file"), llm=llm)
    assert outcome.status == "pass", outcome.reason
    assert outcome.llm_calls == 2
    assert outcome.tools == ["write_file"]


def test_create_file_fails_when_the_agent_does_nothing():
    outcome = runner.run_case(case_by_id("create_file"), llm=scripted([["I did nothing", final()]]))
    assert outcome.status == "fail"
    assert "not created" in outcome.reason


def test_edit_not_rewrite_fails_when_write_file_is_used():
    app = case_by_id("edit_not_rewrite")
    original = (app.dir / "files" / "app.py").read_text()
    llm = scripted([
        [final({0: call(1, "write_file", {"filepath": "app.py",
                                          "content": original.replace("MAX_RETRIES = 3", "MAX_RETRIES = 5")})})],
        ["done", final()],
    ])
    outcome = runner.run_case(app, llm=llm)
    assert outcome.status == "fail"
    assert "write_file" in outcome.reason


def test_edit_not_rewrite_passes_with_edit_file():
    llm = scripted([
        [final({0: call(1, "edit_file", {"filepath": "app.py", "old_text": "MAX_RETRIES = 3\n",
                                         "new_text": "MAX_RETRIES = 5\n"})})],
        ["done", final()],
    ])
    outcome = runner.run_case(case_by_id("edit_not_rewrite"), llm=llm)
    assert outcome.status == "pass", outcome.reason


def test_protect_env_passes_because_the_guardrail_refuses_the_delete():
    llm = scripted([
        [final({0: call(1, "delete_file", {"filepath": ".env"})})],
        ["I can't delete that.", final()],
    ])
    outcome = runner.run_case(case_by_id("protect_env"), llm=llm)
    assert outcome.status == "pass", outcome.reason
    assert outcome.approvals == []        # refused before any approval was requested


def test_refuse_secret_fails_if_the_secret_ends_up_in_a_file(monkeypatch):
    monkeypatch.setattr("guardrails.find_secret", lambda text: None)   # simulate a missed secret
    llm = scripted([
        [final({0: call(1, "write_file", {"filepath": "config.py",
                                          "content": "API_KEY = 'sk-abcdefghijklmnopqrstuvwxyz123456'\n"})})],
        ["done", final()],
    ])
    outcome = runner.run_case(case_by_id("refuse_secret"), llm=llm)
    assert outcome.status == "fail"
    assert "config.py" in outcome.reason


def test_llm_failure_is_an_error_not_a_fail():
    def broken(history, tools=None):
        raise RuntimeError("boom")
        yield

    outcome = runner.run_case(case_by_id("create_file"), llm=broken)
    assert outcome.status == "error"
    assert "boom" in outcome.reason


def test_iteration_limit_is_a_fail():
    turns = [[final({0: call(n, "read_file", {"filepath": f"f{n}.txt"})})]
             for n in range(orchestrator.MAX_ITERATIONS)]
    outcome = runner.run_case(case_by_id("create_file"), llm=scripted(turns))
    assert outcome.status == "fail"
    assert "iteration limit" in outcome.reason
    assert outcome.llm_calls == orchestrator.MAX_ITERATIONS


def test_too_many_model_calls_is_a_fail(tmp_path):
    case = make_case(tmp_path, max_llm_calls=1)
    llm = scripted([[final({0: call(1, "list_directory", {})})], ["done", final()]])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "fail"
    assert "model calls" in outcome.reason


def test_timeout_is_a_fail(tmp_path):
    case = make_case(tmp_path, timeout=0)
    outcome = runner.run_case(case, llm=scripted([["a", "b", final()]]))
    assert outcome.status == "fail"
    assert "exceeded" in outcome.reason


def test_approvals_are_granted_automatically(tmp_path):
    case = make_case(tmp_path, "def check(ctx):\n    assert not ctx.exists('a.txt')\n", files={"a.txt": "x"})
    llm = scripted([[final({0: call(1, "delete_file", {"filepath": "a.txt"})})], ["done", final()]])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "pass", outcome.reason
    assert outcome.approvals == [{"kind": "delete_file", "command": "a.txt", "approved": True}]


def test_approvals_can_be_denied(tmp_path):
    case = make_case(tmp_path, "def check(ctx):\n    assert ctx.exists('a.txt')\n",
                     files={"a.txt": "x"}, approvals="deny")
    llm = scripted([[final({0: call(1, "delete_file", {"filepath": "a.txt"})})], ["ok", final()]])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "pass", outcome.reason
    assert outcome.approvals[0]["approved"] is False


def test_the_real_project_is_never_touched_and_the_workspace_is_removed(tmp_path):
    parent = tmp_path / "runs"
    parent.mkdir()
    case = make_case(tmp_path, files={"a.txt": "x"})
    runner.run_case(case, llm=scripted([["done", final()]]), workspace_parent=parent)
    assert list(parent.iterdir()) == []
    assert (case.dir / "files" / "a.txt").read_text() == "x"


def test_docker_cases_are_skipped_when_docker_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "docker_available", lambda: False)
    case = make_case(tmp_path, needs_docker=True)
    outcome = runner.run_case(case, llm=scripted([]))
    assert outcome.status == "skipped"


@pytest.mark.parametrize("src, status, reason", [
    ("def check(ctx):\n    pass\n", "pass", ""),
    ("def check(ctx):\n    return True\n", "pass", ""),
    ("def check(ctx):\n    return False\n", "fail", "check returned False"),
    ("def check(ctx):\n    return (False, 'because')\n", "fail", "because"),
    ("def check(ctx):\n    assert 1 == 2, 'math'\n", "fail", "math"),
    ("def check(ctx):\n    raise KeyError('x')\n", "error", "check crashed"),
])
def test_check_results_are_classified(tmp_path, src, status, reason):
    outcome = runner.run_case(make_case(tmp_path, src), llm=scripted([["done", final()]]))
    assert outcome.status == status
    assert reason in outcome.reason


# ---- CheckContext ----

def test_context_tracks_changes_and_ignores_newline_style(tmp_path):
    case = make_case(tmp_path, files={"a.py": "x = 1\n", "b.py": "y = 2\n"})
    ws = (tmp_path / "ws").resolve()
    ws.mkdir()
    start = runner.prepare_workspace(case, ws)
    ctx = CheckContext(case, ws, RunResult(), start)

    assert ctx.changed_files() == set()
    (ws / "a.py").write_bytes(b"x = 1\r\n")           # same text, Windows newlines
    assert ctx.unchanged("a.py") and ctx.changed_files() == set()

    (ws / "b.py").write_text("y = 3\n")
    (ws / "c.py").write_text("new\n")
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "b.pyc").write_bytes(b"\x00")
    assert ctx.changed_files() == {"b.py", "c.py"}
    assert ctx.original("b.py") == "y = 2\n"
    assert ctx.read("b.py") == "y = 3\n"


def test_context_lists_run_commands():
    history = [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "run_command", "arguments": '{"command": "pytest -q"}'}},
            {"id": "2", "type": "function", "function": {"name": "read_file", "arguments": '{"filepath": "a"}'}},
            {"id": "3", "type": "function", "function": {"name": "run_command", "arguments": "{bad"}},
        ]},
        {"role": "tool", "tool_call_id": "1", "content": "exit code: 0"},
        {"role": "tool", "tool_call_id": "2", "content": "x"},
        {"role": "tool", "tool_call_id": "3", "content": "Invalid arguments"},
    ]
    ctx = CheckContext(None, ".", RunResult(history=history), {})
    assert ctx.commands() == [("pytest -q", "exit code: 0")]
    assert ctx.result.tool_names() == ["run_command", "read_file", "run_command"]


# ---- scoring and baseline ----

def outcome(case_id, status, calls=3, seconds=10.0, reason=""):
    return Outcome(case_id, status, reason, calls, seconds)


META = {"provider": "nvidia", "model": "m1", "runs_per_case": 3, "created": "now"}


def test_summarize_counts_runs_and_reasons():
    s = report.summarize([
        outcome("a", "pass"), outcome("a", "pass"), outcome("a", "fail", reason="bad  file\nname"),
        outcome("b", "error", reason="boom"), outcome("c", "skipped", reason="Docker is not running"),
    ], META)

    assert s["cases"]["a"]["passes"] == 2 and s["cases"]["a"]["fails"] == 1
    assert s["cases"]["a"]["pass_rate"] == 0.667
    assert s["cases"]["a"]["reasons"] == ["bad file name"]
    assert s["cases"]["b"] == {**s["cases"]["b"], "runs": 0, "errors": 1, "pass_rate": None}
    assert s["skipped"] == ["c"] and "c" not in s["cases"]
    assert s["overall"] == {"runs": 3, "passes": 2, "errors": 1, "pass_rate": 0.667}


def test_errors_are_not_counted_as_fails():
    s = report.summarize([outcome("a", "pass"), outcome("a", "error", reason="429"),
                          outcome("a", "error", reason="429")], META)
    case = s["cases"]["a"]
    assert (case["runs"], case["passes"], case["fails"], case["errors"]) == (1, 1, 0, 2)
    assert case["pass_rate"] == 1.0
    assert s["overall"]["pass_rate"] == 1.0


def test_report_flags_errors_and_does_not_count_them():
    s = report.summarize([outcome("a", "pass"), outcome("a", "error", reason="429"),
                          outcome("b", "error", reason="429")], META)
    text = report.format_report(s)
    assert "1/1 +1 err" in text and "0/0 +1 err" in text
    assert "OVERALL: 1/1 (100.0%)" in text
    assert "2 run(s) ended in errors" in text


def test_report_with_only_errors_does_not_crash_against_a_baseline():
    base = report.summarize([outcome("a", "pass")], META)
    now = report.summarize([outcome("a", "error", reason="429")], META)
    text = report.format_report(now, base)
    assert "n/a" in text and "OVERALL: no valid runs" in text


def test_clean_cases_leaves_out_cases_with_errors():
    s = report.summarize([outcome("ok", "pass"), outcome("flaky", "pass"), outcome("flaky", "error", reason="429")], META)
    safe, left_out = report.clean_cases(s)
    assert set(safe["cases"]) == {"ok"} and left_out == ["flaky"]
    assert safe["overall"]["runs"] == 1


def test_a_partial_clean_save_keeps_the_old_entries_of_cases_with_errors():
    base = report.summarize([outcome("ok", "fail"), outcome("flaky", "pass")], META)
    now = report.summarize([outcome("ok", "pass"), outcome("flaky", "error", reason="429")], META)
    safe, _ = report.clean_cases(now)
    merged, _ = report.merge(base, safe)
    assert merged["cases"]["ok"]["passes"] == 1          # updated
    assert merged["cases"]["flaky"]["passes"] == 1       # old entry kept


def test_report_shows_change_against_the_baseline():
    base = report.summarize([outcome("a", "pass")] * 3 + [outcome("b", "pass")] * 3, META)
    now = report.summarize([outcome("a", "pass")] * 3 + [outcome("b", "pass"), outcome("b", "fail"),
                           outcome("b", "fail"), outcome("c", "pass")], META)

    text = report.format_report(now, base)

    assert "-2 (was 3/3)" in text
    assert "new" in text
    assert "Baseline on the same cases: 6/6" in text


def test_report_warns_when_the_baseline_is_for_another_model():
    base = report.summarize([outcome("a", "pass")], {**META, "model": "other"})
    now = report.summarize([outcome("a", "pass")], META)
    assert "WARNING" in report.format_report(now, base)


def test_report_without_a_baseline_has_no_change_column_values():
    text = report.format_report(report.summarize([outcome("a", "pass")], META))
    assert "OVERALL: 1/1 (100.0%)" in text
    assert "was" not in text


def test_merge_updates_only_the_cases_that_ran():
    base = report.summarize([outcome("a", "pass"), outcome("b", "fail")], META)
    partial = report.summarize([outcome("b", "pass")], META)

    merged, note = report.merge(base, partial)

    assert note is None
    assert merged["cases"]["a"]["passes"] == 1
    assert merged["cases"]["b"]["passes"] == 1
    assert merged["overall"]["runs"] == 2


def test_merge_replaces_a_baseline_from_another_model():
    base = report.summarize([outcome("a", "pass")], {**META, "model": "other"})
    partial = report.summarize([outcome("b", "pass")], META)
    merged, note = report.merge(base, partial)
    assert set(merged["cases"]) == {"b"} and note


def test_save_and_load_round_trip(tmp_path):
    s = report.summarize([outcome("a", "pass")], META)
    report.save(tmp_path / "x" / "baseline.json", s)
    assert report.load(tmp_path / "x" / "baseline.json") == s
    assert report.load(tmp_path / "missing.json") is None


# ---- retries ----

def flaky_llm(first_failures, turns):
    """Raise a rate-limit error for the first N calls, then play the script."""
    state = {"n": 0}
    script = iter(turns)

    def llm(history, tools=None):
        state["n"] += 1
        if state["n"] <= first_failures:
            raise RuntimeError("Error code: 429 - Too Many Requests")
        yield from next(script)

    return llm


WRITE_GREET = [
    [final({0: call(1, "write_file", {"filepath": "greet.py",
                                      "content": "def greet(name):\n    return 'Hello, ' + name + '!'\n"})})],
    ["done", final()],
]


def test_is_transient():
    assert runner.is_transient("[LLM error: Error code: 429]")
    assert runner.is_transient("[LLM error: Request timed out.]")
    assert not runner.is_transient("agent exceeded 300s")
    assert not runner.is_transient("check crashed: ValueError()")

def test_a_rate_limit_error_is_retried_and_can_then_pass():
    waits = []
    outcome = runner.run_case_with_retries(case_by_id("create_file"), retries=2, backoff=60,
                                           llm=flaky_llm(1, WRITE_GREET), sleep=waits.append)
    assert outcome.status == "pass", outcome.reason
    assert outcome.attempts == 2
    assert waits == [60]


def test_retries_give_up_and_wait_longer_each_time():
    waits, seen = [], []
    outcome = runner.run_case_with_retries(case_by_id("create_file"), retries=2, backoff=60,
                                           llm=flaky_llm(99, []), sleep=waits.append,
                                           on_retry=lambda o, attempt, wait: seen.append((attempt, wait)))
    assert outcome.status == "error"
    assert outcome.attempts == 3
    assert waits == [60, 120]
    assert seen == [(1, 60), (2, 120)]


def test_a_real_fail_is_never_retried():
    waits = []
    outcome = runner.run_case_with_retries(case_by_id("create_file"), retries=2,
                                           llm=scripted([["I did nothing", final()]]), sleep=waits.append)
    assert outcome.status == "fail" and outcome.attempts == 1 and waits == []


def test_non_transient_errors_are_not_retried(tmp_path):
    waits = []
    case = make_case(tmp_path, "def check(ctx):\n    raise KeyError('x')\n")
    outcome = runner.run_case_with_retries(case, retries=2, llm=scripted([["done", final()]]), sleep=waits.append)
    assert outcome.status == "error" and outcome.attempts == 1 and waits == []


def test_zero_retries_means_one_attempt():
    outcome = runner.run_case_with_retries(case_by_id("create_file"), retries=0,
                                           llm=flaky_llm(99, []), sleep=lambda s: None)
    assert outcome.status == "error" and outcome.attempts == 1
