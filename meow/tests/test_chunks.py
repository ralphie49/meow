import chunks
from chunks import chunk_file

PY = '''import os

LIMIT = 5


def alpha(x):
    return x + 1


@decorator
def beta(y):
    """Docstring."""
    return y * 2


class Gamma:
    def method(self):
        return 3
'''


def _by_first_line(items):
    return {c.first_line: c for c in items}


def test_python_functions_and_classes_become_separate_chunks_with_line_ranges():
    found = _by_first_line(chunk_file("pkg/mod.py", PY))
    assert (found["def alpha(x):"].start, found["def alpha(x):"].end) == (6, 7)
    assert (found["def beta(y):"].start, found["def beta(y):"].end) == (10, 13)     # starts at the decorator
    assert found["class Gamma:"].start == 16 and found["class Gamma:"].end == 18


def test_code_between_functions_is_kept_as_its_own_chunk():
    found = _by_first_line(chunk_file("pkg/mod.py", PY))
    leftover = found["import os"]
    assert "LIMIT = 5" in leftover.text and leftover.start == 1


def test_every_chunk_starts_with_the_path_header():
    for chunk in chunk_file("pkg/mod.py", PY):
        assert chunk.text.startswith("# pkg/mod.py\n")


def test_decorator_line_is_not_used_as_the_shown_first_line():
    assert "def beta(y):" in {c.first_line for c in chunk_file("m.py", PY)}
    assert "@decorator" not in {c.first_line for c in chunk_file("m.py", PY)}


def test_a_long_class_is_split_into_its_methods():
    methods = "\n".join(f"    def m{i}(self):\n        return {i}\n" for i in range(40))
    text = "class Big:\n" + methods
    firsts = {c.first_line for c in chunk_file("big.py", text)}
    assert "def m0(self):" in firsts and "def m39(self):" in firsts


def test_a_long_function_is_cut_into_windows():
    body = "\n".join(f"    x{i} = {i}" for i in range(150))
    chunks_found = chunk_file("long.py", "def f():\n" + body + "\n")
    assert len(chunks_found) >= 5
    assert all(c.end - c.start + 1 <= chunks.WINDOW_LINES for c in chunks_found)


def test_a_python_file_with_a_syntax_error_falls_back_to_windows():
    found = chunk_file("broken.py", "def f(:\n    pass\n")
    assert len(found) == 1 and found[0].start == 1


def test_other_files_are_cut_into_windows_of_thirty_lines():
    text = "\n".join(f"line {i}" for i in range(1, 71))
    found = chunk_file("notes.txt", text)
    assert [(c.start, c.end) for c in found] == [(1, 30), (31, 60), (61, 70)]


def test_blank_files_have_no_chunks():
    assert chunk_file("empty.py", "\n\n  \n") == []
    assert chunk_file("empty.txt", "") == []


def test_chunk_text_is_capped():
    text = "def f():\n" + "    x = '" + "a" * 5000 + "'\n"
    assert all(len(c.text) <= chunks.MAX_CHUNK_CHARS for c in chunk_file("big.py", text))
