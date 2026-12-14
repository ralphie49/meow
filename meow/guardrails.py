import re
from pathlib import Path

import toolchains

MAX_READ_BYTES = 200_000
MAX_WRITE_BYTES = 2_000_000
MAX_OUTPUT_CHARS = 20_000

SECRET_PATTERNS = [
    ("AWS access key", re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}")),
    ("private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("OpenAI-style API key", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}")),
    ("NVIDIA API key", re.compile(r"(?<![A-Za-z0-9])nvapi-[A-Za-z0-9_-]{20,}")),
    ("GitHub token", re.compile(r"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Slack token", re.compile(r"(?<![A-Za-z0-9])xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}")),
    # formats with a distinctive prefix: almost no false positives, so they apply everywhere
    ("Stripe key", re.compile(r"(?<![A-Za-z0-9])[sr]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("npm token", re.compile(r"(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}")),
    ("PyPI token", re.compile(r"(?<![A-Za-z0-9])pypi-AgE[A-Za-z0-9_-]{50,}")),
    ("Hugging Face token", re.compile(r"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}")),
    ("GitLab token", re.compile(r"(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{20,}")),
    ("SendGrid key", re.compile(r"(?<![A-Za-z0-9])SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}")),
    ("JSON web token", re.compile(r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("Azure storage key", re.compile(r"AccountKey=[A-Za-z0-9+/]{40,}={0,2}")),
]

# Broader patterns, used ONLY on what is about to be sent to an external tool. They would wrongly refuse a
# README or a test that contains a sample URL, so they are not part of SECRET_PATTERNS. The orchestrator
# lets through a match that the user typed themselves.
OUTGOING_PATTERNS = [
    ("credential assignment", re.compile(
        r"(?i)(?<![A-Za-z0-9])[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)s?"
        r"[\w.-]*\s*[:=]\s*[\"']?[^\s\"',;&]{8,}")),
    ("password inside a URL", re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s:@/]+:[^\s:@/]{3,}@[^\s/]+")),
    ("bearer token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{20,}")),
]

SENSITIVE_DIRS = {".git"}
SENSITIVE_NAMES = {".env", ".npmrc", ".pypirc", ".netrc"}
ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
SENSITIVE_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")

# commands that fetch and run code, publish, or create projects from templates: never allowed (see toolchains.py)
BLOCKED_SUBCOMMANDS = toolchains.blocked_subcommands()
BLOCKED_PYTHON_MODULES = {"ensurepip"}


def find_secret(text):
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return name
    return None


def find_outgoing_secrets(text):
    """[(name, matched text)] for the broader patterns that apply to data leaving for an external tool."""
    return [(name, m.group(0)) for name, pattern in OUTGOING_PATTERNS for m in pattern.finditer(text)]


def check_path(rel_path):
    parts = [p.lower() for p in Path(rel_path).parts]
    if not parts:
        return None
    name = parts[-1]
    if any(p in SENSITIVE_DIRS for p in parts):
        return "files inside .git are protected"
    if name in SENSITIVE_NAMES or (name.startswith(".env.") and name not in ENV_TEMPLATES):
        return f"'{name}' is a protected credentials file"
    if Path(name).suffix in SENSITIVE_SUFFIXES:
        return f"'{name}' looks like a key or certificate file"
    if name.startswith(SENSITIVE_PREFIXES):
        return f"'{name}' looks like an SSH key"
    return None


def check_content(content, scan=None):
    size = len(content.encode("utf-8", errors="replace"))
    if size > MAX_WRITE_BYTES:
        return f"content is {size} bytes, the limit is {MAX_WRITE_BYTES}"
    secret = find_secret(content if scan is None else scan)
    if secret:
        return f"content looks like it contains a secret ({secret}). Remove it and load it from an environment variable instead"
    return None


def check_read_size(size):
    if size > MAX_READ_BYTES:
        return f"file is {size} bytes, the limit is {MAX_READ_BYTES}"
    return None


def truncate_output(text, limit=None):
    limit = MAX_OUTPUT_CHARS if limit is None else limit
    if not text or len(text) <= limit:
        return text or ""
    half = limit // 2
    omitted = len(text) - 2 * half
    return f"{text[:half]}\n[... {omitted} characters truncated ...]\n{text[-half:]}"


def _python_violation(args):
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "-":
            return "python reading code from stdin is not allowed. Run a script file that the task needs, or report that you cannot do this"
        if arg.startswith("--"):
            i += 1
            continue
        if arg.startswith("-"):
            letters = arg[1:]
            if letters[0] == "m" or (letters.endswith("m") and "c" not in letters):
                module = letters[1:] if letters[0] == "m" and len(letters) > 1 else (args[i + 1] if i + 1 < len(args) else "")
                if module in BLOCKED_PYTHON_MODULES:
                    return f"python -m {module} is not allowed"
                return None
            if "c" in letters:
                return "python -c is not allowed. Do not look for another way to run this code; if it is not part of what the user asked, skip it"
        elif arg.endswith(".py"):
            return None
        i += 1
    return None


def check_command_args(parts):
    program, args = parts[0], parts[1:]
    if program == "python":
        return _python_violation(args)
    inline = toolchains.inline_code_violation(program, args)
    if inline:
        return inline
    blocked = BLOCKED_SUBCOMMANDS.get(program)
    if blocked:
        for arg in args:
            if arg == "--":
                break
            if arg.startswith("-"):
                continue
            if arg in blocked:
                return f"'{program} {arg}' is not allowed"
    return None