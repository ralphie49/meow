import json

import pytest

import chunks
import docs_only
import languages
from evals import runner

from test_evals import call, case_by_id, final, scripted

SAMPLES = {
    "a.js": ("// top\n/** doc */\nfunction podium(entries) {\n  return entries.slice(0, 3); // x\n}\n"
             "const double = (n) => n * 2;\nconst tri = async (n) => {\n  return n * 3;\n};\n"
             "class A {\n  static make(x) {\n    return new A();\n  }\n}\n",
             {"podium": (3, 5), "double": (6, 6), "tri": (7, 9), "make": (11, 13)}),
    "A.java": ("public class A {\n    /** Doc. */\n    public static int[] top(int[] xs) {\n        return xs;\n    }\n"
               "    A() {\n    }\n}\n", {"top": (3, 5), "A": (6, 7)}),
    "m.go": ("package m\n\n// Top returns.\nfunc Top(xs []int) []int {\n\treturn xs\n}\n\nfunc (s *S) Run() {\n}\n",
             {"Top": (4, 6), "Run": (8, 9)}),
    "m.rs": ("fn top<'a>(xs: &'a [i32]) -> &'a [i32] {\n    let c = '{';\n    xs\n}\npub fn run() {}\n",
             {"top": (1, 4), "run": (5, 5)}),
    "m.c": ("#include <stdio.h>\nint main(void) {\n  printf(\"{\");\n  return 0;\n}\nint proto(int);\n"
            "static int f(int a)\n{\n  return a;\n}\n", {"main": (2, 5), "f": (7, 10)}),
    "m.rb": ("class A\n  def top(xs)\n    xs.sort.first(3) if xs\n  end\n  def run\n    [1].each do |x|\n      puts x\n"
             "    end\n  end\nend\n", {"top": (2, 4), "run": (5, 9)}),
    "m.php": ("<?php\nfunction top($xs) {\n  return array_slice($xs, 0, 3);\n}\n", {"top": (2, 4)}),
    "m.kt": ("fun top(xs: List<Int>): List<Int> {\n  return xs\n}\n", {"top": (1, 3)}),
    "m.sh": ("top() {\n  echo hi\n}\nfunction run {\n  :\n}\n", {"top": (1, 3), "run": (4, 6)}),
}


@pytest.mark.parametrize("path", SAMPLES)
def test_functions_are_found_with_their_line_ranges(path):
    text, expected = SAMPLES[path]
    found = {span.name: (span.start, span.end) for span in languages.function_spans(path, text)}
    assert found == expected


def test_unknown_files_have_no_functions_and_no_comment_syntax():
    assert languages.function_spans("notes.txt", "function f() {}") == []
    assert not languages.known("notes.txt")
    assert languages.code_only("x", "notes.txt") is None


@pytest.mark.parametrize("path, text, expected", [
    ("a.js", "const u = 'http://x'; // c\nlet t = `a // b`; /* z */ y();\n", "const u = 'http://x'; let t = `a // b`; y();"),
    ("m.rs", "fn f<'a>(x: &'a str) { let c = '{'; } // done\n", "fn f<'a>(x: &'a str) { let c = '{'; }"),
    ("m.c", "char c = '\"'; /* \" */ int x;\n", "char c = '\"'; int x;"),
    ("m.rb", "puts \"# not\" # real\n=begin\nblock\n=end\nx = 1\n", 'puts "# not" x = 1'),
    ("m.lua", "local s = '--x' -- c\n--[[ block\n]] y()\n", "local s = '--x' y()"),
])
def test_comments_are_removed_but_strings_are_kept(path, text, expected):
    assert languages.code_only(text, path) == expected


def test_an_unterminated_comment_makes_the_file_unreadable():
    assert languages.code_only("/* open", "a.ts") is None
    assert languages.function_spans("a.ts", "/* open\nfunction f() {}\n") == []


def test_line_numbers_survive_comment_removal():
    text = "a\n/* two\nlines */\nb\n"
    stripped, _ = languages.scan(text, "x.js")
    assert stripped.splitlines()[3] == "b" and len(stripped.splitlines()) == 4


def test_the_doc_block_above_a_function_is_found():
    text, _ = SAMPLES["A.java"]
    span = next(s for s in languages.function_spans("A.java", text) if s.name == "top")
    assert languages.doc_start("A.java", text, span) == 2


# ---- chunking ----

def test_javascript_gets_one_chunk_per_function_with_its_doc_comment():
    js = ("import x from 'y';\n\n/** Returns the top three. */\nfunction podium(entries) {\n  return entries.slice(0, 3);\n}\n\n"
          "const double = (n) => n * 2;\n")
    found = {c.first_line: c for c in chunks.chunk_file("league/results.js", js)}
    podium = found["function podium(entries) {"]
    assert (podium.start, podium.end) == (3, 6) and "Returns the top three" in podium.text
    assert (found["const double = (n) => n * 2;"].start,) == (8,)
    assert "import x from 'y';" in found


def test_a_function_inside_another_stays_in_the_outer_chunk():
    js = "function outer() {\n  function inner() {\n    return 1;\n  }\n  return inner();\n}\n"
    assert [(c.start, c.end) for c in chunks.chunk_file("a.js", js)] == [(1, 6)]


def test_files_with_no_functions_still_fall_back_to_windows():
    assert [(c.start, c.end) for c in chunks.chunk_file("data.yml", "a: 1\nb: 2\n")] == [(1, 2)]


# ---- the docstring-only gate in other languages ----

def test_doc_comment_requests_are_recognised():
    assert docs_only.is_docs_only_request("Find it and add a short doc comment to it.")
    assert docs_only.is_docs_only_request("Add a JSDoc to slugify.")
    assert docs_only.is_docs_only_request("Write a Javadoc for the method.")
    assert not docs_only.is_docs_only_request("Fix the bug and add a JSDoc.")


JS_OLD = "function f(x) {\n  return x + 1;\n}\n"


@pytest.mark.parametrize("new, changed", [
    ("/** Add one. */\nfunction f(x) {\n  return x + 1;\n}\n", False),
    ("function f(x) {\n  // add one\n  return   x + 1;\n}\n", False),
    ("/** Add one. */\nfunction f(x) {\n  return x + 2;\n}\n", True),
    (JS_OLD + "function g() {}\n", True),
])
def test_a_comment_edit_is_not_a_code_change_in_javascript(new, changed):
    assert docs_only.changes_code(JS_OLD, new, "a.js") is changed


@pytest.mark.parametrize("path, old", [
    ("a.js", 'function f() {\n  // TODO: write this\n  return "soon";\n}\n'),
    ("a.js", "function f() {}\n"),
    ("A.java", 'class A {\n  void f() {\n    throw new UnsupportedOperationException("not implemented");\n  }\n}\n'),
    ("m.rs", "fn f() {\n    todo!()\n}\n"),
    ("m.go", 'func F() string {\n\t// TODO\n\treturn ""\n}\n'),
    ("m.rb", "def f\n  # TODO: later\n  nil\nend\n"),
])
def test_a_doc_comment_on_a_placeholder_is_detected(path, old):
    lines = old.splitlines()
    index = next(i for i, line in enumerate(lines) if "f(" in line.lower() or line.startswith("def f") or "fn f" in line)
    lines.insert(index, "// Documentation." if not path.endswith(".rb") else "# Documentation.")
    assert docs_only.stub_with_new_docstring(old, "\n".join(lines) + "\n", path) == "f" or \
        docs_only.stub_with_new_docstring(old, "\n".join(lines) + "\n", path) == "F"


@pytest.mark.parametrize("path, old", [
    ("a.js", "function limit() {\n  return 50;\n}\n"),
    ("a.js", "function f(x) {\n  // TODO: speed this up\n  return [...x].sort().slice(0, 3);\n}\n"),
    ("A.java", 'class A {\n  void f(int x) {\n    if (x < 0) throw new IllegalArgumentException("negative");\n  }\n}\n'),
])
def test_real_functions_are_not_placeholders_in_other_languages(path, old):
    lines = old.splitlines()
    index = next(i for i, line in enumerate(lines) if "(" in line and "{" in line)
    lines.insert(index, "// Documentation.")
    assert docs_only.stub_with_new_docstring(old, "\n".join(lines) + "\n", path) is None


# ---- the JavaScript eval case end to end ----

def _scripted_run(edits):
    case = case_by_id("search_js_project")
    turns = [[final({0: call(1, "search_codebase", {"query": "three highest scores"})})]]
    for n, edit in enumerate(edits, start=2):
        turns.append([final({0: call(n, "edit_file", edit)})])
    turns.append(["done", final()])
    return runner.run_case(case, llm=scripted(turns))


def test_a_comment_on_the_right_javascript_function_passes():
    outcome = _scripted_run([{"filepath": "league/results.js", "old_text": "function podium(entries) {\n",
                              "new_text": "/** The three highest entries, largest first. */\nfunction podium(entries) {\n"}])
    assert outcome.status == "pass", outcome.reason


def test_a_comment_on_the_javascript_placeholder_is_refused():
    outcome = _scripted_run([{"filepath": "league/scores.js", "old_text": "function threeHighestScoresLabel(scores) {\n",
                              "new_text": "/** Top three. */\nfunction threeHighestScoresLabel(scores) {\n"}])
    assert outcome.status == "fail"
    text = json.dumps(outcome.history)
    assert "unfinished placeholder" in text and "Other files your search found" in text


def test_rewriting_the_javascript_placeholder_is_refused():
    outcome = _scripted_run([{"filepath": "league/scores.js", "old_text": '  return "Top 3 coming soon";',
                              "new_text": "  return [...scores].sort((a, b) => b - a).slice(0, 3);"}])
    assert outcome.status == "fail"
    assert "wrong place" in json.dumps(outcome.history)


def test_deleting_the_todo_comment_does_not_hide_a_javascript_placeholder():
    old = 'function f() {\n  // TODO: write this\n  return "soon";\n}\n'
    new = '/** Documentation. */\nfunction f() {\n  return "soon";\n}\n'
    assert docs_only.stub_with_new_docstring(old, new, "a.js") == "f"
    real_old = "function f(x) {\n  // TODO: speed this up\n  return [...x].sort().slice(0, 3);\n}\n"
    real_new = "/** Documentation. */\nfunction f(x) {\n  return [...x].sort().slice(0, 3);\n}\n"
    assert docs_only.stub_with_new_docstring(real_old, real_new, "a.js") is None