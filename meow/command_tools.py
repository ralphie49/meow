import os
import re
import shlex
from guardrails import check_command_args

ALLOWED_PROGRAMS = ["pytest", "python", "pip", "npm", "node", "mvn", "cargo", "go"]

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