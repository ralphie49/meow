import json

import pytest

import docs_only
from evals import runner

from test_evals import call, case_by_id, final, scripted


@pytest.mark.parametrize("text", [
    "Find it and add a short docstring to it. Do not change any other file.",
    "Add a docstring to parse_date.",
])
def test_docstring_only_requests_are_recognised(text):
    assert docs_only.is_docs_only_request(text)


@pytest.mark.parametrize("text", [
    "Fix the bug and add a docstring.",
    "Implement slugify with a docstring: add a docstring too.",
    "Rename the function and add a docstring.",
    "Add a function that sums a list.",
    "",
])
def test_other_requests_are_not(text):
    assert not docs_only.is_docs_only_request(text)


def test_docstrings_comments_and_whitespace_are_not_code_changes():
    old = "def f(x):\n    return x + 1\n"
    assert not docs_only.changes_code(old, 'def f(x):\n    """Add one."""\n    return x + 1\n')
    assert not docs_only.changes_code(old, "def f(x):\n    # add one\n    return   x + 1\n")
    assert docs_only.changes_code(old, 'def f(x):\n    """Add one."""\n    return x + 2\n')
    assert docs_only.changes_code(old, "def f(x):\n    return x + 1\n\ndef g():\n    pass\n")


def test_unparseable_source_is_never_blocked():
    assert not docs_only.changes_code("def f(:\n", "def f(x):\n    return 1\n")


def _edit_scores(new_body):
    return call(2, "edit_file", {
        "filepath": "league/scores.py",
        "old_text": 'def three_highest_scores_label(scores):\n    # TODO: show the three highest scores here\n    return "Top 3 coming soon"',
        "new_text": new_body})


def test_rewriting_the_look_alike_is_refused_and_the_file_stays_unchanged():
    case = case_by_id("search_misleading_names")
    llm = scripted([
        [final({0: call(1, "search_codebase", {"query": "three highest scores"})})],
        [final({0: _edit_scores('def three_highest_scores_label(scores):\n    """Top three."""\n'
                                '    return sorted(scores, reverse=True)[:3]')})],
        ["I could not find it", final()],
    ])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "fail"
    assert "wrong place" in json.dumps(outcome.history)
    assert "Other files your search found" in json.dumps(outcome.history)


def test_a_docstring_only_edit_on_the_right_function_is_still_allowed():
    case = case_by_id("search_misleading_names")
    llm = scripted([
        [final({0: call(1, "edit_file", {
            "filepath": "league/results.py",
            "old_text": "def podium(entries):\n",
            "new_text": 'def podium(entries):\n    """The three highest entries, largest first."""\n'})})],
        ["Added the docstring to podium in league/results.py.", final()],
    ])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "pass", outcome.reason