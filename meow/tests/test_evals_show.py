import json

from evals import show

RECORD = {
    "case_id": "missing_file", "status": "fail", "reason": "the agent changed files: ['list_files.py']",
    "llm_calls": 3, "seconds": 4.2, "tools": ["read_file", "write_file"], "approvals": [],
    "final_text": "I could not find it.",
    "history": [
        {"role": "system", "content": "SYSTEM PROMPT SHOULD NOT SHOW"},
        {"role": "user", "content": "Read helpers/utils.py"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "read_file", "arguments": '{"filepath": "helpers/utils.py"}'}}]},
        {"role": "tool", "tool_call_id": "1", "content": "Error reading helpers/utils.py: not found"},
        {"role": "assistant", "content": "Let me search.", "tool_calls": [
            {"id": "2", "type": "function", "function": {"name": "write_file", "arguments": '{"filepath": "list_files.py"}'}}]},
        {"role": "tool", "tool_call_id": "2", "content": "Successfully wrote list_files.py"},
    ],
}


def test_render_shows_the_story_without_the_system_prompt():
    text = show.render(RECORD)
    assert "FAIL" in text and "list_files.py" in text
    assert "SYSTEM PROMPT" not in text
    assert text.index("CALL read_file") < text.index("CALL write_file")
    assert "-> Error reading helpers/utils.py: not found" in text
    assert "[2] SAID: Let me search." in text


def test_render_clips_long_messages():
    record = {**RECORD, "history": [{"role": "tool", "tool_call_id": "1", "content": "x" * 1000}]}
    assert "more characters" in show.render(record, limit=50)


def test_main_lists_a_folder_and_prints_a_file(tmp_path, capsys):
    (tmp_path / "missing_file-1.json").write_text(json.dumps(RECORD))
    (tmp_path / "missing_file-2.json").write_text(json.dumps({**RECORD, "status": "pass", "reason": ""}))

    assert show.main([str(tmp_path)]) == 0
    listing = capsys.readouterr().out
    assert "missing_file-1.json" in listing and "FAIL" in listing and "PASS" in listing

    assert show.main([str(tmp_path / "missing_file-1.json")]) == 0
    assert "CALL write_file" in capsys.readouterr().out


def test_main_reports_a_missing_path(capsys):
    assert show.main(["nope.json"]) == 2
