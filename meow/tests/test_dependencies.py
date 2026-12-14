from dependencies import build_graph
from file_tools import FileTools


def _edges(workspace):
    return {(edge["from"], edge["to"]) for edge in build_graph(FileTools(workspace))["edges"]}


def test_python_imports_produce_local_dependency_edges(tmp_path):
    (tmp_path / "app.py").write_text("from helpers.text import slugify\n")
    (tmp_path / "helpers").mkdir()
    (tmp_path / "helpers" / "__init__.py").write_text("")
    (tmp_path / "helpers" / "text.py").write_text("def slugify(value):\n    return value\n")

    assert ("app.py", "helpers/text.py") in _edges(tmp_path)


def test_javascript_relative_imports_resolve_extensions(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.ts").write_text('import { value } from "./value";\n')
    (tmp_path / "src" / "value.ts").write_text("export const value = 1;\n")

    assert ("src/app.ts", "src/value.ts") in _edges(tmp_path)


def test_graph_reports_bounded_scan_metadata(tmp_path):
    (tmp_path / "broken.py").write_text("from (")

    graph = build_graph(FileTools(tmp_path))

    assert graph["scanned_files"] == 1
    assert graph["supported_files"] == 1
    assert graph["edges"] == []


def test_go_dependency_graph_only_reads_import_declarations(tmp_path):
    (tmp_path / "go.mod").write_text("module example.test/app\n")
    (tmp_path / "main.go").write_text(
        'package main\nimport (\n "example.test/app/internal"\n "fmt"\n)\n'
        'func main() { _ = "example.test/app/not-a-dependency" }\n'
    )
    (tmp_path / "internal").mkdir()
    (tmp_path / "internal" / "module.go").write_text("package internal\n")

    assert _edges(tmp_path) == {("main.go", "internal/module.go")}
