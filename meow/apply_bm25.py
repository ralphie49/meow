"""Applies the BM25 search change to your project. Run it from the folder that holds file_tools.py:
    python apply_bm25.py
Safe to run twice. It edits file_tools.py, orchestrator.py and tests/test_file_tools.py in place
and keeps their line endings."""
import sys
from pathlib import Path


def edit(path, pairs):
    path = Path(path)
    raw = path.read_bytes().decode("utf-8")
    eol = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    before = text
    for old, new in pairs:
        if new in text:
            continue                                   # already applied
        if text.count(old) != 1:
            sys.exit(f"{path}: expected exactly one match for:\n{old}\nfound {text.count(old)}. Nothing written.")
        text = text.replace(old, new)
    if text == before:
        print(f"already patched: {path}")
        return
    path.write_bytes(text.replace("\n", eol).encode("utf-8"))
    print(f"patched {path}")


edit("file_tools.py", [
    ("import sandbox\n", "import code_search\nimport sandbox\n"),
    ('''    def search_codebase(self,query,path="."):
        matches=[]
        for rel in self._all_files(path):
            try:
                full = self._resolve_safe(rel)
                if check_read_size(full.stat().st_size):
                    continue
                if query in full.read_text(encoding="utf-8"):
                    matches.append(rel)
            except (ValueError, OSError, UnicodeDecodeError):
                continue
        return "\\n".join(matches) if matches else "No match found"''',
     '''    def search_codebase(self, query, path="."):
        documents = []
        for rel in self._all_files(path):
            try:
                full = self._resolve_safe(rel)
                if check_read_size(full.stat().st_size):
                    continue
                documents.append((rel, full.read_text(encoding="utf-8")))
            except (ValueError, OSError, UnicodeDecodeError):
                continue
        return truncate_output(code_search.rank(documents, query))'''),
])

edit("orchestrator.py", [
    ('"description": "Search the contents of every file in the workspace for a text string. Returns the paths of files that contain it.",',
     '"description": "Search the files of the workspace. Pass a few keywords that describe what you are looking for (for example \'discount quantity 50\'); '
     'names like BULK_THRESHOLD are split into words (bulk, threshold). Returns the best matching files, most relevant first, each with its matching lines and line numbers, '
     'so you can often tell from the result which file to open. A file that contains your exact text ranks first. Matching is by words, so use words the code is likely to contain.",'),
    ('"description": "The text to search for inside file contents"',
     '"description": "Keywords or an exact piece of text to look for in file contents"'),
])

edit("tests/test_file_tools.py", [
    ('    assert tools.search_codebase("needle") == "sub/a.py"\n',
     '    assert tools.search_codebase("needle").splitlines()[0] == "sub/a.py"\n'),
    ('    assert tools.search_codebase("needle") == "ok.py"\n',
     '    result = tools.search_codebase("needle")\n    assert result.splitlines()[0] == "ok.py"\n    assert "big.txt" not in result and "bin.dat" not in result\n'),
])
print("done. Now run: python -m pytest tests/test_file_tools.py tests/test_code_search.py -q")
