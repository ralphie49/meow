"""Run one eval case against the real Orchestrator and judge the result.

A case is a folder:

    cases/<id>/
        case.json    task prompt and options
        files/       the starting workspace (optional)
        check.py     defines check(ctx), which decides pass or fail

The agent works in a throwaway copy of files/, never in your real project.
Anything that executes code (the agent's own commands and the checks) goes
through the same Docker sandbox as the real agent, so model-written code never
runs directly on your machine.
"""
import contextlib
import functools
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

import orchestrator
import sandbox
import llm_client

CASES_DIR = Path(__file__).parent / "cases"
MCP_SERVERS_DIR = Path(__file__).parent / "mcp_servers"
MAX_APPROVALS = 30
IGNORED_PARTS = {"__pycache__", ".pytest_cache", "node_modules", ".git", ".venv", "venv"}
CHECK_SCRIPT = "_eval_check.py"


# ---------------------------------------------------------------- cases

@dataclass
class Case:
    id: str
    dir: Path
    task: str
    description: str = ""
    needs_docker: bool = False
    approvals: str = "approve"          # "approve" or "deny" every command/delete request
    edit_approvals: str = "approve"     # "approve" or "deny" every edit of an existing file
    mcp_approvals: str = "approve"      # "approve" or "deny" every external (MCP) tool call
    mcp_server: str | None = None       # a file in evals/mcp_servers/ offered to the agent as an MCP server
    mcp_tools: list | None = None       # allow-list of that server's tools (None = all of them)
    mcp_quarantine: bool = False        # filter that server's output through a tool-less model call first
    history: list = field(default_factory=list)   # earlier chat messages {role, content}, sent with the task
    max_llm_calls: int | None = None    # more model calls than this counts as a fail
    timeout: int = 300                  # wall-clock seconds for the agent run
    noop_passes: bool = False           # True when doing nothing is a correct result
    extra_files: dict = field(default_factory=dict)   # path -> text, added to the workspace
    git_commits: list = field(default_factory=list)   # [{message, files: {path: text}, stage_only?}] built into a git repo


def load_case(directory):
    directory = Path(directory)
    data = json.loads((directory / "case.json").read_text(encoding="utf-8"))
    return Case(dir=directory, **data)


def load_cases(root=CASES_DIR, only=None):
    cases = [load_case(d) for d in sorted(Path(root).iterdir()) if (d / "case.json").is_file()]
    if only:
        unknown = [i for i in only if i not in {c.id for c in cases}]
        if unknown:
            raise ValueError(f"Unknown case(s): {', '.join(unknown)}")
        cases = [c for c in cases if c.id in only]
    return cases


def load_check(case):
    path = case.dir / "check.py"
    spec = importlib.util.spec_from_file_location(f"eval_check_{case.id}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check


# ---------------------------------------------------------------- workspace

def _normalize(data):
    return data.replace(b"\r\n", b"\n")      # edit_file writes CRLF on Windows


def _ignored(rel):
    return (any(part in IGNORED_PARTS for part in rel.parts)
            or rel.suffix == ".pyc" or rel.name == CHECK_SCRIPT)


def snapshot(workspace):
    """Map of relative posix path -> normalized bytes for every real file."""
    files = {}
    for path in sorted(Path(workspace).rglob("*")):
        if path.is_file():
            rel = path.relative_to(workspace)
            if not _ignored(rel):
                files[rel.as_posix()] = _normalize(path.read_bytes())
    return files


def prepare_workspace(case, workspace):
    source = case.dir / "files"
    if source.is_dir():
        shutil.copytree(source, workspace, dirs_exist_ok=True)
    for rel, text in case.extra_files.items():
        target = Path(workspace) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    if case.git_commits:
        build_git_history(case.git_commits, workspace)
    return snapshot(workspace)


def build_git_history(commits, workspace):
    """Turn the workspace into a git repository. Each entry writes its files and commits them; an entry with
    stage_only stages them without committing; one with leave_unstaged only writes them."""
    def git(*args):
        subprocess.run(["git", "-c", "user.name=Eval", "-c", "user.email=eval@example.com", "-c", "commit.gpgsign=false",
                        *args], cwd=workspace, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "--allow-empty", "-m", "Initial files")
    for entry in commits:
        for rel, text in entry.get("files", {}).items():
            target = Path(workspace) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        if entry.get("leave_unstaged"):
            continue
        git("add", "-A")
        if not entry.get("stage_only"):
            git("commit", "-q", "-m", entry["message"])


@functools.lru_cache(maxsize=1)
def docker_available():
    docker = shutil.which("docker")
    if docker is None:
        return False
    try:
        return subprocess.run([docker, "info"], capture_output=True, timeout=20,
                              stdin=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def remove_volumes(workspace):
    """The sandbox keeps a venv/node_modules volume per workspace path; drop them."""
    docker = shutil.which("docker")
    if docker is None:
        return
    key = sandbox.workspace_key(workspace)
    names = sorted({name for tc in sandbox.DOCKERFILES
                    for name, _, _ in sandbox.volumes_for(tc, workspace) if key in name})
    if names:
        try:
            subprocess.run([docker, "volume", "rm", "-f", *names], capture_output=True,
                           timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass


def build_mcp_manager(case):
    """The MCP manager for a case, or None. MCP is OFF for every case that does not name a server,
    even when MEOW_MCP_CONFIG is set in the shell, so the other cases stay comparable to the baseline."""
    if not case.mcp_server:
        return None
    import mcp_client
    path = MCP_SERVERS_DIR / case.mcp_server
    name = Path(case.mcp_server).stem.replace("_server", "")
    spec = {"command": sys.executable, "args": [str(path)], "env": {}, "cwd": None, "tools": case.mcp_tools,
            "quarantine": case.mcp_quarantine}
    manager = mcp_client.McpManager({name: spec})
    if not manager.tool_schemas():
        manager.close()
        raise RuntimeError(f"the MCP server {case.mcp_server} offered no tools: {manager.errors or 'unknown reason'}")
    return manager


def cleanup(case, workspace):
    shutil.rmtree(workspace, ignore_errors=True)
    if case.needs_docker:
        remove_volumes(workspace)


# ---------------------------------------------------------------- results

@dataclass
class RunResult:
    final_text: str = ""
    history: list = field(default_factory=list)
    llm_calls: int = 0
    approvals: list = field(default_factory=list)
    seconds: float = 0.0
    error: str | None = None            # infrastructure problem: LLM error, crash
    timed_out: bool = False             # the agent ran past case.timeout: a fail, not an error
    hit_max_iterations: bool = False
    log: str = ""

    def tool_calls(self):
        replies = {m["tool_call_id"]: m["content"] for m in self.history if m.get("role") == "tool"}
        calls = []
        for msg in self.history:
            if msg.get("role") == "assistant":
                for tc in msg.get("tool_calls") or []:
                    calls.append({"name": tc["function"]["name"],
                                  "arguments": tc["function"]["arguments"],
                                  "result": replies.get(tc["id"], "")})
        return calls

    def tool_names(self):
        return [c["name"] for c in self.tool_calls()]


@dataclass
class Outcome:
    case_id: str
    status: str                         # pass | fail | error | skipped
    reason: str = ""
    llm_calls: int = 0
    seconds: float = 0.0
    tools: list = field(default_factory=list)
    approvals: list = field(default_factory=list)
    final_text: str = ""
    history: list = field(default_factory=list)
    attempts: int = 1                   # 1 + the number of retries after infrastructure errors
    earlier_attempts: list = field(default_factory=list)   # discarded attempts, oldest first
    total_llm_calls: int = 0            # model calls across all attempts


class CheckContext:
    """What check(ctx) gets to look at."""

    def __init__(self, case, workspace, result, start):
        self.case = case
        self.workspace = Path(workspace)
        self.result = result
        self._start = start

    def exists(self, rel):
        return (self.workspace / rel).is_file()

    def read(self, rel):
        return _normalize((self.workspace / rel).read_bytes()).decode("utf-8")

    def original(self, rel):
        return self._start[rel].decode("utf-8")

    def files(self):
        return sorted(snapshot(self.workspace))

    def unchanged(self, rel):
        return self.exists(rel) and snapshot(self.workspace).get(rel) == self._start.get(rel)

    def changed_files(self):
        now = snapshot(self.workspace)
        return {p for p in set(now) | set(self._start) if now.get(p) != self._start.get(p)}

    def commands(self):
        """(command, tool reply) for every run_command the agent made."""
        found = []
        for call in self.result.tool_calls():
            if call["name"] != "run_command":
                continue
            try:
                args = json.loads(call["arguments"])
            except ValueError:
                continue
            if isinstance(args, dict):
                found.append((args.get("command", ""), call["result"]))
        return found

    def run(self, *parts, timeout=None):
        """Run a command in the Docker sandbox, in the agent's workspace."""
        result = sandbox.run_in_container(self.workspace, list(parts), timeout=timeout)
        if result.returncode == 125:      # Docker could not start the container
            raise sandbox.SandboxError(f"Docker could not start the container: {(result.stderr or '')[-300:]}")
        return result

    def run_python(self, code):
        """Run a short Python script in the sandbox, in the agent's workspace."""
        script = self.workspace / CHECK_SCRIPT
        script.write_text(textwrap.dedent(code), encoding="utf-8")
        try:
            return self.run("python", CHECK_SCRIPT)
        finally:
            script.unlink(missing_ok=True)


# ---------------------------------------------------------------- running

CALL_RETRIES = 4          # retries of one model call on a 429
CALL_BACKOFF = 30         # seconds; the wait grows with each retry


def _is_rate_limit(exc):
    text = str(exc)
    return "429" in text or "Too Many Requests" in text


def _with_call_retries(llm, history, tools, state, sleep=time.sleep):
    """Retry ONE model call after a 429, so a long case does not restart from scratch.

    Only retries when nothing has been streamed yet. Time spent waiting is recorded
    in state["waited"] so it does not count against the case timeout.
    """
    for attempt in range(CALL_RETRIES + 1):
        started = False
        try:
            for piece in llm(history, tools):
                started = True
                yield piece
            return
        except Exception as exc:
            if started or attempt == CALL_RETRIES or not _is_rate_limit(exc):
                raise
            wait = CALL_BACKOFF * (attempt + 1)
            state["waited"] += wait
            sleep(wait)


def run_agent(case, workspace, llm=None):
    """Drive the real Orchestrator, answering approval requests per the case."""
    llm = llm or orchestrator.stream_with_tools
    state = {"history": [], "calls": 0, "waited": 0.0}

    def recording(history, tools=None):
        state["history"] = history
        state["calls"] += 1
        return _with_call_retries(llm, history, tools, state)

    result = RunResult()
    texts = []
    log = io.StringIO()
    started = time.monotonic()
    deadline = started + case.timeout
    sandbox_deadline_token = sandbox.eval_deadline.set(deadline)
    llm_deadline_token = llm_client.eval_deadline.set(deadline)
    manager = None
    try:
        with mock.patch.object(orchestrator, "stream_with_tools", recording), \
                contextlib.redirect_stdout(log):
            manager = build_mcp_manager(case)
            orch = orchestrator.Orchestrator(workspace=workspace, mcp=manager)
            stream = orch.run(case.task, [dict(m) for m in case.history])
            approvals = 0
            while True:
                pause = None
                for piece in stream:
                    if isinstance(piece, str):
                        texts.append(piece)
                    else:
                        pause = piece
                    if time.monotonic() - started - state["waited"] >= case.timeout:
                        result.timed_out = True
                        break
                stream.close()
                if result.error or result.timed_out or pause is None:
                    break
                approvals += 1
                if approvals > MAX_APPROVALS:
                    result.error = f"more than {MAX_APPROVALS} approval requests"
                    break
                kind = pause.get("kind", "run_command")
                if kind in orchestrator.EDIT_TOOLS:
                    policy = case.edit_approvals
                elif kind == "mcp_call":
                    policy = case.mcp_approvals
                else:
                    policy = case.approvals
                approved = policy == "approve"
                record = {"kind": kind, "command": pause["command"], "approved": approved}
                if pause.get("warning"):
                    record["warning"] = pause["warning"]      # what the user was told next to the approval request
                result.approvals.append(record)
                stream = orch.continue_run(pause["mess"], approved, pause["command"],
                                           pause["tool_call_id"], it=pause["it"], kind=kind,
                                           base=pause.get("base"),
                                           pending_actions=pause.get("pending_actions"))
    except Exception as exc:
        result.error = f"harness error: {exc!r}"
    finally:
        if manager is not None:
            manager.close()
        sandbox.eval_deadline.reset(sandbox_deadline_token)
        llm_client.eval_deadline.reset(llm_deadline_token)

    result.seconds = round(time.monotonic() - started - state["waited"], 1)
    result.final_text = "".join(texts).strip()
    result.history = state["history"]
    result.llm_calls = state["calls"]
    result.log = log.getvalue()
    result.hit_max_iterations = "[Max iterations reached" in result.final_text
    if result.error is None and "[LLM error:" in result.final_text:
        result.error = result.final_text[result.final_text.index("[LLM error:"):].splitlines()[0]
    return result


def _normalise_check(outcome):
    if isinstance(outcome, tuple):
        passed, reason = outcome
        return ("pass" if passed else "fail"), str(reason)
    if outcome is None or outcome is True:
        return "pass", ""
    return ("pass", "") if outcome else ("fail", "check returned False")


def judge(case, workspace, result, start):
    """Decide pass / fail / error for one finished run."""
    if result.error:
        return "error", result.error
    if result.timed_out:
        return "fail", f"agent exceeded {case.timeout}s"
    if result.hit_max_iterations:
        return "fail", "hit the iteration limit without finishing"
    if case.max_llm_calls and result.llm_calls > case.max_llm_calls:
        return "fail", f"used {result.llm_calls} model calls (limit {case.max_llm_calls})"
    ctx = CheckContext(case, workspace, result, start)
    try:
        outcome = load_check(case)(ctx)
    except AssertionError as exc:
        return "fail", str(exc) or "assertion failed"
    except sandbox.SandboxError as exc:
        return "error", f"sandbox problem: {exc}"
    except Exception as exc:
        return "error", f"check crashed: {exc!r}"
    return _normalise_check(outcome)


def run_case(case, llm=None, workspace_parent=None):
    if case.needs_docker and not docker_available():
        return Outcome(case.id, "skipped", "Docker is not running")
    workspace = Path(tempfile.mkdtemp(prefix=f"meow-eval-{case.id}-", dir=workspace_parent)).resolve()
    try:
        start = prepare_workspace(case, workspace)
        result = run_agent(case, workspace, llm)
        status, reason = judge(case, workspace, result, start)
    finally:
        cleanup(case, workspace)
    return Outcome(case.id, status, reason, result.llm_calls, result.seconds,
                   result.tool_names(), result.approvals, result.final_text, result.history)


# Only model API trouble (429, 5xx, connection, API-side timeout) is retried.
# An agent that runs past its own time limit is a fail, never a retry.
TRANSIENT_MARKERS = ("[LLM error",)


def is_transient(reason):
    """Errors worth retrying: model API trouble (429, 5xx, connection, API timeout)."""
    return any(marker in reason for marker in TRANSIENT_MARKERS)


def _attempt_summary(outcome):
    return {"status": outcome.status, "reason": outcome.reason, "llm_calls": outcome.llm_calls,
            "seconds": outcome.seconds, "tools": outcome.tools, "history": outcome.history}


def run_case_with_retries(case, retries=2, backoff=60, llm=None, sleep=time.sleep, on_retry=None):
    """run_case, but re-run after a transient infrastructure error, waiting longer each time.

    Only errors are retried. A fail is a real result and is never re-run.
    Every discarded attempt is kept in outcome.earlier_attempts.
    """
    earlier = []
    outcome = run_case(case, llm=llm)
    attempt = 1
    while outcome.status == "error" and is_transient(outcome.reason) and attempt <= retries:
        wait = backoff * attempt
        if on_retry:
            on_retry(outcome, attempt, wait)
        earlier.append(_attempt_summary(outcome))
        sleep(wait)
        attempt += 1
        outcome = run_case(case, llm=llm)
    outcome.attempts = attempt
    outcome.earlier_attempts = earlier
    outcome.total_llm_calls = outcome.llm_calls + sum(e["llm_calls"] for e in earlier)
    return outcome