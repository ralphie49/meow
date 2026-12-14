"""Best-effort local source dependency graph for planning prompts."""
import ast
import re
from pathlib import PurePosixPath

from guardrails import check_read_size

MAX_FILES = 1000
MAX_FILE_BYTES = 256_000
MAX_EDGES = 500
SOURCE_SUFFIXES = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".go",
    ".rs", ".h", ".hpp", ".hh", ".cpp", ".cc", ".c", ".cs", ".php", ".rb",
}

_JS_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(|\brequire\s*\()\s*["']([^"']+)["']|"""
    r"""\bimport\s*["']([^"']+)["']"""
)
_JAVA_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)(?:\.\*)?\s*;", re.M)
_GO_IMPORT = re.compile(r'^\s*import\s+(?:\(\s*([\s\S]*?)\s*\)|"([^"]+)")', re.M)
_RUST_MOD = re.compile(r"^\s*mod\s+([A-Za-z_]\w*)\s*;", re.M)
_RUST_USE = re.compile(r"^\s*use\s+crate::([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)", re.M)
_CPP_INCLUDE = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.M)
_RUBY_REQUIRE = re.compile(r"""^\s*require_relative\s+["']([^"']+)["']""", re.M)
_PHP_REQUIRE = re.compile(r"""^\s*(?:require|include)(?:_once)?\s*\(?\s*["']([^"']+)["']""", re.M)
_CS_NAMESPACE = re.compile(r"^\s*namespace\s+([\w.]+)", re.M)
_CS_USING = re.compile(r"^\s*using\s+([\w.]+)\s*;", re.M)


def _python_imports(path, text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    package = list(PurePosixPath(path).parent.parts)
    if PurePosixPath(path).name == "__init__.py":
        current = package
    else:
        current = package
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                root = current[:max(0, len(current) - node.level + 1)]
                module = ".".join(root + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            if module:
                imports.append(module)
            for alias in node.names:
                imports.append(".".join(part for part in (module, alias.name) if part))
    return imports


def _imports(path, text, go_module):
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        return "python", _python_imports(path, text)
    if suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
        return "javascript", [a or b for a, b in _JS_IMPORT.findall(text)]
    if suffix == ".java":
        return "java", _JAVA_IMPORT.findall(text)
    if suffix == ".go":
        found = []
        for block, single in _GO_IMPORT.findall(text):
            found.extend([single] if single else re.findall(r'"([^"]+)"', block))
        return "go", [p[len(go_module):].lstrip("/") for p in found
                      if go_module and (p == go_module or p.startswith(go_module + "/"))]
    if suffix == ".rs":
        return "rust", _RUST_MOD.findall(text) + _RUST_USE.findall(text)
    if suffix in {".h", ".hpp", ".hh", ".cpp", ".cc", ".c"}:
        return "c-cpp", _CPP_INCLUDE.findall(text)
    if suffix == ".rb":
        return "ruby", _RUBY_REQUIRE.findall(text)
    if suffix == ".php":
        return "php", _PHP_REQUIRE.findall(text)
    if suffix == ".cs":
        return "csharp", _CS_USING.findall(text)
    return "", []


def _python_index(files):
    index = {}
    for path in files:
        posix = PurePosixPath(path)
        if posix.suffix != ".py":
            continue
        parts = list(posix.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        while parts and parts[0] in {"src", "app"}:
            parts.pop(0)
        if parts:
            dotted = ".".join(parts)
            index.setdefault(dotted, set()).add(path)
            index.setdefault(parts[-1], set()).add(path)
    return index


def _resolve_python(module, index):
    paths = index.get(module, set())
    return next(iter(paths)) if len(paths) == 1 else None


def _resolve_relative(path, spec, files):
    target = PurePosixPath(path).parent.joinpath(spec)
    candidates = [target.as_posix()]
    if not target.suffix:
        candidates.extend(target.with_suffix(suffix).as_posix()
                          for suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
                                         ".py", ".java", ".go", ".rs", ".rb", ".php"))
        candidates.extend((target / f"index{suffix}").as_posix()
                          for suffix in (".js", ".jsx", ".ts", ".tsx"))
        candidates.append((target / "__init__.py").as_posix())
    return next((candidate for candidate in candidates if candidate in files), None)


def _resolve_go(path, package, files):
    directory = PurePosixPath(path).parent.joinpath(package).as_posix()
    members = sorted(
        candidate for candidate in files
        if PurePosixPath(candidate).parent.as_posix() == directory
        and candidate.endswith(".go")
    )
    return members[0] if members else None


def build_graph(file_tools):
    """Return bounded local edges and scan counts; unresolved imports are not guessed."""
    paths = [p for p in file_tools._all_files() if PurePosixPath(p).suffix.lower() in SOURCE_SUFFIXES]
    considered = paths[:MAX_FILES]
    contents = {}
    unsupported = 0
    skipped = 0
    for path in considered:
        try:
            full = file_tools._resolve_safe(path)
            size = full.stat().st_size
            if size > MAX_FILE_BYTES or check_read_size(size):
                skipped += 1
                continue
            contents[path] = full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError):
            skipped += 1
            continue

    go_module = ""
    try:
        go_mod = file_tools._resolve_safe("go.mod")
        match = re.search(r"^\s*module\s+(\S+)", go_mod.read_text(encoding="utf-8"), re.M)
        go_module = match.group(1) if match else ""
    except (OSError, UnicodeDecodeError, ValueError):
        pass

    py_index = _python_index(contents)
    java_packages = {}
    cs_namespaces = {}
    for path, text in contents.items():
        java = re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.M)
        if java:
            java_packages[f"{java.group(1)}.{PurePosixPath(path).stem}"] = path
        if PurePosixPath(path).suffix.lower() == ".cs":
            namespace = _CS_NAMESPACE.search(text)
            if namespace:
                cs_namespaces[namespace.group(1)] = path

    edges = set()
    unresolved = set()
    supported_files = 0
    for path, text in contents.items():
        kind, imports = _imports(path, text, go_module)
        if not kind:
            unsupported += 1
            continue
        supported_files += 1
        for spec in imports:
            target = None
            if kind == "python":
                target = _resolve_python(spec, py_index)
            elif kind in {"javascript", "c-cpp", "ruby", "php"} and (
                    spec.startswith(".") or kind in {"c-cpp", "ruby", "php"}):
                target = _resolve_relative(path, spec, contents)
            elif kind == "java":
                target = java_packages.get(spec)
            elif kind == "go":
                target = _resolve_go(path, spec, contents)
            elif kind == "rust":
                target = _resolve_relative(path, spec.replace("::", "/"), contents)
                if target is None and "/" not in spec:
                    target = _resolve_relative(path, spec, contents)
            elif kind == "csharp":
                target = cs_namespaces.get(spec)
            if target and target != path:
                edges.add((path, target))
            elif target is None and (spec.startswith(".") or kind in {"java", "rust", "csharp"}):
                unresolved.add(f"{path} -> {spec}")

    ordered = sorted(edges)
    return {
        "scanned_files": len(contents),
        "skipped_files": skipped,
        "supported_files": supported_files,
        "unsupported_files": unsupported,
        "edge_count": len(ordered),
        "edges": [{"from": source, "to": target} for source, target in ordered[:MAX_EDGES]],
        "truncated_edges": max(0, len(ordered) - MAX_EDGES),
        "unresolved_local_imports": sorted(unresolved)[:100],
        "unresolved_import_count": len(unresolved),
        "truncated_files": max(0, len(paths) - MAX_FILES),
    }
