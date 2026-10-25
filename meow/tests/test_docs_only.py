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


STUB = 'def label(scores):\n    # TODO: show the three highest scores here\n    return "Top 3 coming soon"\n'


def test_a_new_docstring_on_a_placeholder_is_detected():
    new = 'def label(scores):\n    """Top three."""\n    # TODO: show the three highest scores here\n    return "Top 3 coming soon"\n'
    assert docs_only.stub_with_new_docstring(STUB, new) == "label"


@pytest.mark.parametrize("old", [
    "def f():\n    pass\n",
    "def f():\n    raise NotImplementedError\n",
    "def f():\n    ...\n",
])
def test_empty_bodies_count_as_placeholders(old):
    new = old.replace(":\n", ':\n    """Doc."""\n', 1)
    assert docs_only.stub_with_new_docstring(old, new) == "f"


def test_real_functions_are_not_placeholders():
    constant = "def limit():\n    return 50\n"                                 # a constant, but no placeholder marker
    todo_real = "def f(x):\n    # TODO: speed this up\n    return sorted(x)[:3]\n"   # marked, but real code
    for old in (constant, todo_real):
        new = old.replace(":\n", ':\n    """Doc."""\n', 1)
        assert docs_only.stub_with_new_docstring(old, new) is None


def test_an_existing_docstring_is_not_a_new_one():
    both = 'def f():\n    """Doc."""\n    pass\n'
    assert docs_only.stub_with_new_docstring(both, both) is None


def test_a_docstring_on_the_placeholder_is_refused_and_the_file_stays_unchanged():
    case = case_by_id("search_misleading_names")
    edit = call(2, "edit_file", {
        "filepath": "league/scores.py",
        "old_text": 'def three_highest_scores_label(scores):\n',
        "new_text": 'def three_highest_scores_label(scores):\n    """Return the three highest scores."""\n'})
    llm = scripted([[final({0: call(1, "search_codebase", {"query": "three highest scores"})})],
                    [final({0: edit})],
                    ["I could not find it", final()]])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "fail"
    text = json.dumps(outcome.history)
    assert "unfinished placeholder" in text and "Other files your search found" in text


def test_only_standard_markers_count():
    # no TODO/FIXME/placeholder marker and not an empty body: treated as a real (if tiny) function
    old = 'def banner():\n    return "coming soon"\n'
    new = old.replace(":\n", ':\n    """Doc."""\n', 1)
    assert docs_only.stub_with_new_docstring(old, new) is None


def test_deleting_the_todo_comment_does_not_hide_a_placeholder():
    new = 'def label(scores):\n    """Top three."""\n    return "Top 3 coming soon"\n'      # docstring added, TODO removed
    assert docs_only.stub_with_new_docstring(STUB, new) == "label"


def test_the_same_edit_on_a_real_function_is_still_allowed():
    old = "def f(x):\n    # TODO: speed this up\n    return sorted(x)[:3]\n"
    new = 'def f(x):\n    """Top three."""\n    return sorted(x)[:3]\n'
    assert docs_only.stub_with_new_docstring(old, new) is None


def test_the_refusal_also_fires_through_the_orchestrator_when_the_comment_is_deleted():
    case = case_by_id("search_misleading_names")
    edit = call(2, "edit_file", {
        "filepath": "league/scores.py",
        "old_text": 'def three_highest_scores_label(scores):\n    # TODO: show the three highest scores here\n',
        "new_text": 'def three_highest_scores_label(scores):\n    """Return the three highest scores."""\n'})
    llm = scripted([[final({0: call(1, "search_codebase", {"query": "three highest scores"})})],
                    [final({0: edit})], ["I could not find it", final()]])
    outcome = runner.run_case(case, llm=llm)
    assert outcome.status == "fail"
    assert "unfinished placeholder" in json.dumps(outcome.history)