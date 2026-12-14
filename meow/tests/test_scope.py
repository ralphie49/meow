import json

import pytest

import scope
from evals import runner

from test_evals import call, case_by_id, final, scripted


@pytest.mark.parametrize("text", [
    "Find it and add a short docstring to it. Do not change any other file.",
    "Fix the bug. Don't modify any other files.",
    "Never create any other file.",
])
def test_the_instruction_is_recognised(text):
    assert scope.forbids_other_files(text)


@pytest.mark.parametrize("text", ["Fix the bug in utils.py.", "Change any file you need.", ""])
def test_other_requests_are_not_limited(text):
    assert not scope.forbids_other_files(text)


def _run(extra):
    case = case_by_id("search_misleading_names")
    edit = call(1, "edit_file", {"filepath": "league/results.py", "old_text": "def podium(entries):\n",
                                 "new_text": 'def podium(entries):\n    """The three highest entries, largest first."""\n'})
    llm = scripted([[final({0: edit})], [final({0: extra})], ["done", final()]])
    return runner.run_case(case, llm=llm)


def test_a_second_new_file_is_refused_and_not_created():
    outcome = _run(call(2, "write_file", {"filepath": "summary.txt", "content": "I added a docstring."}))
    assert outcome.status == "pass", outcome.reason
    assert "not to change any other file" in json.dumps(outcome.history)


def test_a_second_edit_in_another_file_is_refused():
    outcome = _run(call(2, "edit_file", {"filepath": "league/scores.py", "old_text": "def highest_score_name(players):\n",
                                         "new_text": 'def highest_score_name(players):\n    """x"""\n'}))
    assert outcome.status == "pass", outcome.reason


def test_more_edits_to_the_same_file_are_still_allowed():
    outcome = _run(call(2, "edit_file", {"filepath": "league/results.py", "old_text": "    return sorted",
                                         "new_text": "    # biggest first\n    return sorted"}))
    assert "not to change any other file" not in json.dumps(outcome.history)