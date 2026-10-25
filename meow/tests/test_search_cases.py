import pytest

from evals import runner
from evals.runner import RunResult

CASES = {
    "search_deep_project": ("pipeline/delivery/sender.py", "def push(", "pipeline/delivery/poll.py"),
    "search_misleading_names": ("league/results.py", "def podium(", "league/scores.py"),
}


def _run(case_id, tmp_path, edit):
    case = next(c for c in runner.load_cases() if c.id == case_id)
    workspace = (tmp_path / "ws").resolve()
    workspace.mkdir()
    start = runner.prepare_workspace(case, workspace)
    try:
        edit(workspace)
        return runner.judge(case, workspace, RunResult(final_text="done", llm_calls=1), start)
    finally:
        runner.cleanup(case, workspace)


def _add_docstring(workspace, rel, marker):
    path = workspace / rel
    lines = path.read_text().splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith(marker):
            lines.insert(i + 1, '    """A short description."""\n')
            break
    else:
        raise AssertionError(f"{marker} not found in {rel}")
    path.write_text("".join(lines))


@pytest.mark.parametrize("case_id", CASES)
def test_a_docstring_on_the_right_function_passes(case_id, tmp_path):
    rel, marker, _ = CASES[case_id]
    status, reason = _run(case_id, tmp_path, lambda ws: _add_docstring(ws, rel, marker))
    assert status == "pass", reason


@pytest.mark.parametrize("case_id", CASES)
def test_a_docstring_on_a_look_alike_fails(case_id, tmp_path):
    _, _, decoy = CASES[case_id]
    marker = "def wait_until(" if case_id == "search_deep_project" else "def highest_score_name("
    status, _ = _run(case_id, tmp_path, lambda ws: _add_docstring(ws, decoy, marker))
    assert status == "fail"


@pytest.mark.parametrize("case_id", CASES)
def test_changing_the_code_fails(case_id, tmp_path):
    rel, marker, _ = CASES[case_id]

    def edit(ws):
        _add_docstring(ws, rel, marker)
        path = ws / rel
        path.write_text(path.read_text() + "\nEXTRA = 1\n")

    status, _ = _run(case_id, tmp_path, edit)
    assert status == "fail"
