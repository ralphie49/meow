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


def command_rejection_reason(command):
    try:
        parts = split_command(command)
    except ValueError:
        return "The command could not be parsed (unbalanced quotes?)"
    if not parts:
        return "The command is empty"
    if parts[0] == "git":
        return GIT_REFUSED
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