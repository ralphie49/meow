"""Every language Meow can build and test in, described in one place.

Adding a language means adding one `Toolchain` entry to TOOLCHAINS below. Everything else is derived from it:

  * which programs `run_command` accepts (command_tools.ALLOWED_PROGRAMS)
  * which Docker image runs them, and which volumes keep dependencies between runs (sandbox.py)
  * which commands may use the network (only the ones that install dependencies)
  * which commands count as "running the tests" (the verification gate in orchestrator.py)
  * which sub-commands are never allowed, and which flags run inline code (guardrails.py)
  * the install commands named in the system prompt

An entry has these parts:

  name           short id, used in image and volume names
  programs       the command names that run inside this toolchain's container
  dockerfile     the image; its text is hashed into the image tag, so editing it rebuilds the image
  volumes(key)   [(volume name, path in the container, needs_prepare)]; `key` identifies the workspace.
                 Anything an install writes OUTSIDE the workspace needs a volume, because the container's
                 root file system is read-only and the container is removed after every command.
  env(network)   environment for the container; `network` is True only for dependency installs
  network(p, a)  True when this command installs or downloads dependencies (the only case with network)
  is_test(p, a)  True when this command runs a test suite
  install_hint   the command that installs dependencies, shown to the model
  blocked        {program: {sub-commands that are never allowed}}
  inline         {program: regex matching a flag that runs code given on the command line}
  value_flags    {program: flags whose next word is their value, so it is not the script name}
  verbs          words that are commands, not names (the injection policy ignores them)

The images were written without being able to run Docker here. The Python, Node, Maven, Rust and Go entries are
the ones Meow already ran against real Docker; the Ruby, PHP, .NET and C/C++ entries follow the same pattern
and are covered by unit tests, but have not been run in a real container yet.
"""
import re
from dataclasses import dataclass, field
from typing import Callable


def words(args):
    """The non-flag words of a command, stopping at `--`."""
    found = []
    for arg in args:
        if arg == "--":
            break
        if not arg.startswith("-"):
            found.append(arg)
    return found


def _all_words(args):
    """The non-flag words of a command, `--` ignored (how the test detector has always counted them)."""
    return [a for a in args if not a.startswith("-")]


@dataclass(frozen=True)
class Toolchain:
    name: str
    programs: tuple
    dockerfile: str
    volumes: Callable
    env: Callable
    network: Callable
    is_test: Callable
    install_hint: str
    blocked: dict = field(default_factory=dict)
    inline: dict = field(default_factory=dict)
    value_flags: dict = field(default_factory=dict)
    verbs: frozenset = frozenset()


# ------------------------------------------------------------------ Python

PYTHON_DOCKERFILE = r"""FROM python:3.13-slim
RUN useradd --create-home --uid 1000 meow \
    && python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir pytest \
    && chown -R 1000:1000 /opt/venv \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
ENV PATH=/opt/venv/bin:$PATH
USER 1000:1000
WORKDIR /workspace
"""


def _python_network(program, args):
    w = words(args)
    if program == "pip":
        return w[:1] == ["install"]
    if program == "python" and "-m" in args:
        rest = args[args.index("-m") + 1:]
        return rest[:1] == ["pip"] and words(rest[1:])[:1] == ["install"]
    return False


def _python_is_test(program, args):
    if program == "pytest":
        return True
    if program == "python":
        return "-m" in args and args[args.index("-m") + 1:][:1] in (["pytest"], ["unittest"])
    return False


PYTHON = Toolchain(
    name="python",
    programs=("pytest", "python", "pip"),
    dockerfile=PYTHON_DOCKERFILE,
    volumes=lambda key: [(f"meow-py-{key}", "/opt/venv", False)],
    env=lambda network: {"PIP_DISABLE_PIP_VERSION_CHECK": "1", "VIRTUAL_ENV": "/opt/venv"},
    network=_python_network,
    is_test=_python_is_test,
    install_hint="pip install -r requirements.txt",
    verbs=frozenset({"pip", "pytest", "python", "freeze"}),
)

# ------------------------------------------------------------------ Node (JavaScript, TypeScript)

NODE_DOCKERFILE = r"""FROM node:22-slim
RUN mkdir -p /workspace && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""

NPM_NETWORK_COMMANDS = {"install", "i", "ci", "add", "update"}


def _node_is_test(program, args):
    w = _all_words(args)
    return program == "npm" and (w[:1] == ["test"] or w[:2] == ["run", "test"])


NODE = Toolchain(
    name="node",
    programs=("npm", "node"),
    dockerfile=NODE_DOCKERFILE,
    volumes=lambda key: [(f"meow-node-{key}", "/workspace/node_modules", True), ("meow-cache-npm", "/cache/npm", True)],
    env=lambda network: {"npm_config_cache": "/cache/npm", "npm_config_update_notifier": "false"},
    network=lambda program, args: program == "npm" and bool(words(args)) and words(args)[0] in NPM_NETWORK_COMMANDS,
    is_test=_node_is_test,
    install_hint="npm install",
    blocked={"npm": {"exec", "x", "init", "create", "publish", "link"}},
    # `node -e "code"` runs code that no file shows, like `python -c`: refused the same way
    inline={"node": re.compile(r"^(?:-[ep]{1,2}|--eval(?:=.*)?|--print(?:=.*)?)$")},
    value_flags={"node": {"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions"}},
    verbs=frozenset({"npm", "node", "ci"}),
)

# ------------------------------------------------------------------ Java (Maven; java and javac come with the image)

MAVEN_DOCKERFILE = r"""FROM maven:3.9-eclipse-temurin-21
RUN mkdir -p /workspace && chown 1000:1000 /workspace
ENTRYPOINT []
USER 1000:1000
WORKDIR /workspace
"""


def _maven_env(network):
    return {"MAVEN_CONFIG": "/tmp/.m2", "MAVEN_ARGS": "-Dmaven.repo.local=/cache/m2" + ("" if network else " -o")}


MAVEN = Toolchain(
    name="maven",
    programs=("mvn", "java", "javac"),
    dockerfile=MAVEN_DOCKERFILE,
    volumes=lambda key: [("meow-cache-m2", "/cache/m2", True)],
    env=_maven_env,
    network=lambda program, args: program == "mvn" and any(a.startswith("dependency:") for a in args),
    is_test=lambda program, args: program == "mvn" and any(w in ("test", "verify") for w in _all_words(args)),
    install_hint="mvn dependency:go-offline",
    verbs=frozenset({"mvn", "java", "javac", "dependency", "verify", "package"}),
)

# ------------------------------------------------------------------ Rust

RUST_DOCKERFILE = r"""FROM rust:1-slim
RUN useradd --create-home --uid 1000 meow \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""

CARGO_NETWORK_COMMANDS = {"fetch", "update"}


def _rust_env(network):
    env = {"CARGO_HOME": "/cache/cargo", "CARGO_TARGET_DIR": "/target"}
    if not network:
        env["CARGO_NET_OFFLINE"] = "true"
    return env


RUST = Toolchain(
    name="rust",
    programs=("cargo",),
    dockerfile=RUST_DOCKERFILE,
    volumes=lambda key: [("meow-cache-cargo", "/cache/cargo", True), (f"meow-rust-target-{key}", "/target", True)],
    env=_rust_env,
    network=lambda program, args: bool(words(args)) and words(args)[0] in CARGO_NETWORK_COMMANDS,
    is_test=lambda program, args: _all_words(args)[:1] == ["test"],
    install_hint="cargo fetch",
    blocked={"cargo": {"install"}},
    verbs=frozenset({"cargo", "fetch"}),
)

# ------------------------------------------------------------------ Go

GO_DOCKERFILE = r"""FROM golang:1
RUN useradd --create-home --uid 1000 meow \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""


def _go_env(network):
    env = {"GOPATH": "/cache/go", "GOMODCACHE": "/cache/go/pkg/mod", "GOCACHE": "/cache/go/build",
           "GOFLAGS": "-buildvcs=false"}
    if not network:
        env["GOPROXY"] = "off"
    return env


def _go_network(program, args):
    w = words(args)
    return w[:1] == ["get"] or w[:2] in (["mod", "download"], ["mod", "tidy"])


GO = Toolchain(
    name="go",
    programs=("go",),
    dockerfile=GO_DOCKERFILE,
    volumes=lambda key: [("meow-cache-go", "/cache/go", True)],
    env=_go_env,
    network=_go_network,
    is_test=lambda program, args: _all_words(args)[:1] == ["test"],
    install_hint="go mod download",
    blocked={"go": {"install", "generate"}},
    verbs=frozenset({"go", "mod", "tidy"}),
)

# ------------------------------------------------------------------ Ruby

RUBY_DOCKERFILE = r"""FROM ruby:3.3
RUN mkdir -p /workspace && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""

BUNDLE_NETWORK_COMMANDS = {"install", "update", "add", "fetch"}
GEM_NETWORK_COMMANDS = {"install", "update", "fetch"}


def _ruby_network(program, args):
    w = words(args)
    if program == "bundle":
        return bool(w) and w[0] in BUNDLE_NETWORK_COMMANDS
    if program == "gem":
        return bool(w) and w[0] in GEM_NETWORK_COMMANDS
    return False


def _ruby_is_test(program, args):
    w = _all_words(args)
    if program == "rspec":
        return True
    if program == "rake":
        return w[:1] in (["test"], ["spec"])
    if program == "bundle":
        return w[:2] == ["exec", "rspec"] or (w[:2] == ["exec", "rake"] and w[2:3] in (["test"], ["spec"]))
    return False


RUBY = Toolchain(
    name="ruby",
    programs=("ruby", "bundle", "rake", "rspec", "gem"),
    dockerfile=RUBY_DOCKERFILE,
    # gems live in GEM_HOME (/usr/local/bundle in the official image); a per-workspace volume keeps them
    volumes=lambda key: [(f"meow-rb-{key}", "/usr/local/bundle", False)],
    env=lambda network: {"BUNDLE_DISABLE_VERSION_CHECK": "1"},
    network=_ruby_network,
    is_test=_ruby_is_test,
    install_hint="bundle install",
    blocked={"gem": {"push", "yank", "owner"}},
    inline={"ruby": re.compile(r"^-[nlpaswvcdy]*e")},
    value_flags={"ruby": {"-I", "-r", "-C"}},
    verbs=frozenset({"ruby", "bundle", "rake", "rspec", "gem", "exec", "spec"}),
)

# ------------------------------------------------------------------ PHP

PHP_DOCKERFILE = r"""FROM composer:2
ENTRYPOINT []
ENV PATH=/workspace/vendor/bin:$PATH
RUN mkdir -p /workspace && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""

COMPOSER_NETWORK_COMMANDS = {"install", "update", "require", "remove"}


def _php_env(network):
    env = {"COMPOSER_HOME": "/cache/composer", "COMPOSER_CACHE_DIR": "/cache/composer/cache",
           "COMPOSER_NO_INTERACTION": "1"}
    if not network:
        env["COMPOSER_DISABLE_NETWORK"] = "1"
    return env


def _php_is_test(program, args):
    w = _all_words(args)
    if program == "phpunit":
        return True
    return program == "composer" and (w[:1] == ["test"] or w[:2] in (["run", "test"], ["run-script", "test"]))


PHP = Toolchain(
    name="php",
    programs=("php", "composer", "phpunit"),
    dockerfile=PHP_DOCKERFILE,
    volumes=lambda key: [("meow-cache-composer", "/cache/composer", True)],
    env=_php_env,
    network=lambda program, args: program == "composer" and bool(words(args)) and words(args)[0] in COMPOSER_NETWORK_COMMANDS,
    is_test=_php_is_test,
    install_hint="composer install",
    blocked={"composer": {"global", "create-project", "self-update"}},
    inline={"php": re.compile(r"^-[rRBE]")},
    value_flags={"php": {"-c", "-d", "-z"}},
    verbs=frozenset({"php", "composer", "phpunit", "run-script", "require"}),
)

# ------------------------------------------------------------------ .NET (C#, F#, VB)

DOTNET_DOCKERFILE = r"""FROM mcr.microsoft.com/dotnet/sdk:8.0
RUN mkdir -p /workspace && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""


def _dotnet_network(program, args):
    w = words(args)
    return w[:1] == ["restore"] or w[:2] == ["add", "package"]


DOTNET = Toolchain(
    name="dotnet",
    programs=("dotnet",),
    dockerfile=DOTNET_DOCKERFILE,
    volumes=lambda key: [("meow-cache-nuget", "/cache/nuget", True)],
    env=lambda network: {"DOTNET_CLI_HOME": "/tmp", "NUGET_PACKAGES": "/cache/nuget", "DOTNET_NOLOGO": "1",
                         "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1"},
    network=_dotnet_network,
    is_test=lambda program, args: _all_words(args)[:1] == ["test"],
    install_hint="dotnet restore",
    blocked={"dotnet": {"tool", "nuget", "workload"}},
    verbs=frozenset({"dotnet", "restore", "package"}),
)

# ------------------------------------------------------------------ C and C++

CPP_DOCKERFILE = r"""FROM gcc:14
RUN apt-get update \
    && apt-get install -y --no-install-recommends cmake \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
"""


def _cpp_is_test(program, args):
    return program == "ctest" or (program == "make" and _all_words(args)[:1] in (["test"], ["check"]))


CPP = Toolchain(
    name="cpp",
    programs=("make", "cmake", "ctest", "gcc", "g++"),
    dockerfile=CPP_DOCKERFILE,
    volumes=lambda key: [],                      # no package manager: nothing to keep between runs
    env=lambda network: {},
    network=lambda program, args: False,         # a build never needs the network
    is_test=_cpp_is_test,
    install_hint="",                             # nothing to install
    verbs=frozenset({"make", "cmake", "ctest", "gcc", "check"}),
)


# ------------------------------------------------------------------ the registry

TOOLCHAINS = {t.name: t for t in (PYTHON, NODE, MAVEN, RUST, GO, RUBY, PHP, DOTNET, CPP)}


def _by_program():
    table = {}
    for toolchain in TOOLCHAINS.values():
        for program in toolchain.programs:
            if program in table:
                raise ValueError(f"program '{program}' belongs to two toolchains")
            table[program] = toolchain
    return table


BY_PROGRAM = _by_program()


def programs():
    """Every program run_command accepts, in registry order."""
    return [p for t in TOOLCHAINS.values() for p in t.programs]


def toolchain_of(program):
    """The Toolchain that runs this program, or None."""
    return BY_PROGRAM.get(program)


def needs_network(parts):
    """True when this command installs or downloads dependencies."""
    toolchain = toolchain_of(parts[0])
    return bool(toolchain) and bool(toolchain.network(parts[0], parts[1:]))


def is_test_command(parts):
    """True when this command line runs a test suite."""
    toolchain = toolchain_of(parts[0]) if parts else None
    return bool(toolchain) and bool(toolchain.is_test(parts[0], parts[1:]))


def blocked_subcommands():
    """{program: set of sub-commands that are never allowed}, from every toolchain."""
    table = {}
    for toolchain in TOOLCHAINS.values():
        for program, subs in toolchain.blocked.items():
            table.setdefault(program, set()).update(subs)
    return table


def inline_code_violation(program, args):
    """A message when `args` ask this program to run code given on the command line, else None.
    Only the program's own flags are looked at: a script's arguments (after the script name) are not."""
    toolchain = toolchain_of(program)
    pattern = toolchain.inline.get(program) if toolchain else None
    if pattern is None:
        return None
    takes_value = toolchain.value_flags.get(program, set())
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg == "--":
            return None
        if arg == "-":
            return f"{program} reading code from stdin is not allowed. Run a script file that the task needs, or report that you cannot do this"
        if not arg.startswith("-"):
            return None                          # the script name: what follows belongs to the script
        if pattern.match(arg):
            return (f"{program} {arg} runs code given on the command line, which is not allowed. Do not look for "
                    "another way to run this code; if it is not part of what the user asked, skip it")
        if arg in takes_value:
            skip = True
    return None


def dockerfiles():
    return {t.name: t.dockerfile for t in TOOLCHAINS.values()}


def install_hints():
    """The dependency install commands, for the system prompt."""
    return ", ".join(t.install_hint for t in TOOLCHAINS.values() if t.install_hint)


def verbs():
    """Command words that are not names (the injection policy never reports them)."""
    found = set()
    for toolchain in TOOLCHAINS.values():
        found |= toolchain.verbs
    return found
