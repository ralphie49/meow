import os
import re
import shlex
import toolchains
from guardrails import check_command_args

# every program of every toolchain in toolchains.py
ALLOWED_PROGRAMS = toolchains.programs()

GIT_REFUSED = ("git cannot be run with run_command: the sandbox has no repository, and Meow never commits, pushes or "
               "changes history for you. To look at the repository use the read-only tools git_status, git_diff "
               "(staged=true for staged changes) and git_log. To write a commit message, read the diff with git_diff and "
               "put the message in your answer; do not create a file for it and do not run git commit.")

# Standalone tokens that only mean something to a shell: | || & && ; > >> < 2>&1 2> ...
SHELL_OPERATOR = re.compile(r"^(\|\|?|&&?|;|\d*[<>]{1,2}(&\d+)?)$")
SERVER_START_REJECTION = (
    "This command appears to start a long-running development server. Meow runs commands in a "
    "disposable sandbox that stops when the command ends and does not publish server ports, so "
    "this cannot start a server for the user. Do not retry with another command form. Tell the "
    "user how to start it in their own terminal, then use the project's test or smoke-test command "
    "to validate it."
)


def split_command(command, posix=None):
    if posix is None:
        posix = os.name != "nt"
    parts = shlex.split(command, posix=posix)
    if not posix:
        parts = [
            p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p
            for p in parts
        ]
    return parts


def is_server_start_command(command):
    try:
        parts = split_command(command)
    except ValueError:
        return False
    if not parts:
        return False

    program = os.path.basename(parts[0]).lower().removesuffix(".exe")
    args = parts[1:]
    if program in {"npm", "pnpm", "yarn"}:
        return (
            (args and args[0] == "start")
            or (len(args) >= 2 and args[0] == "run" and args[1].lower() in {
                "start", "dev", "serve", "backend", "server",
            })
        )
    if program in {"uvicorn", "gunicorn"}:
        return True
    if program == "flask":
        return bool(args and args[0] == "run")
    if program == "dotnet":
        return bool(args and args[0] == "run")
    if program == "go":
        return bool(args and args[0] == "run" and any("server" in arg.lower() for arg in args[1:]))
    if program in {"python", "python3", "python3.10", "python3.11", "python3.12", "python3.13"}:
        return any(
            args[index:index + 2] == ["-m", "uvicorn"]
            or args[index:index + 2] == ["-m", "http.server"]
            or (args[index] == "manage.py" and args[index + 1:index + 2] == ["runserver"])
            for index in range(len(args))
        )
    if program == "node":
        index = 0
        while index < len(args):
            arg = args[index]
            if arg in {"-r", "--require", "-i", "--inspect", "--inspect-brk"}:
                index += 2
                continue
            if arg.startswith("-"):
                index += 1
                continue
            script = os.path.basename(arg).lower()
            return bool(re.search(r"(?:^|[._-])server(?:[._-]|$)", script))
    return False


def command_rejection_reason(command):
    try:
        parts = split_command(command)
    except ValueError:
        return "The command could not be parsed (unbalanced quotes?)"
    if not parts:
        return "The command is empty"
    if parts[0] == "git":
        return GIT_REFUSED
    if is_server_start_command(command):
        return SERVER_START_REJECTION
    if parts[0] not in ALLOWED_PROGRAMS:
        return f"Allowed programs: {', '.join(ALLOWED_PROGRAMS)}"
    for p in parts[1:]:
        if SHELL_OPERATOR.match(p):
            return (f"'{p}' is a shell operator, but commands run without a shell, so pipes, "
                    "redirects, '&&', ';' and '2>&1' do not work. Run one plain command. "
                    "The working directory is already the workspace, so use '.' or relative paths")
    return check_command_args(parts)


def is_command_allowed(command):
    return command_rejection_reason(command) is None