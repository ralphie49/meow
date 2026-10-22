import hashlib
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import config
from guardrails import SENSITIVE_DIRS, check_path


class SandboxError(Exception):
    pass


DOCKERFILES = {
    "python": r"""FROM python:3.13-slim
RUN useradd --create-home --uid 1000 meow \
    && python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir pytest \
    && chown -R 1000:1000 /opt/venv \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
ENV PATH=/opt/venv/bin:$PATH
USER 1000:1000
WORKDIR /workspace
""",
    "node": r"""FROM node:22-slim
RUN mkdir -p /workspace && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
""",
    "maven": r"""FROM maven:3.9-eclipse-temurin-21
RUN mkdir -p /workspace && chown 1000:1000 /workspace
ENTRYPOINT []
USER 1000:1000
WORKDIR /workspace
""",
    "rust": r"""FROM rust:1-slim
RUN useradd --create-home --uid 1000 meow \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
""",
    "go": r"""FROM golang:1
RUN useradd --create-home --uid 1000 meow \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace
USER 1000:1000
WORKDIR /workspace
""",
}

PROGRAM_TOOLCHAINS = {
    "python": "python",
    "pytest": "python",
    "pip": "python",
    "npm": "node",
    "node": "node",
    "mvn": "maven",
    "cargo": "rust",
    "go": "go",
}

NPM_NETWORK_COMMANDS = {"install", "i", "ci", "add", "update"}
CARGO_NETWORK_COMMANDS = {"fetch", "update"}


def toolchain_for(program):
    try:
        return PROGRAM_TOOLCHAINS[program]
    except KeyError:
        raise SandboxError(f"No sandbox environment for '{program}'")


def image_name(toolchain):
    digest = hashlib.sha256(DOCKERFILES[toolchain].encode("utf-8")).hexdigest()[:8]
    return f"meow-{toolchain}:{digest}"


def workspace_key(workspace):
    return hashlib.sha1(str(workspace).lower().encode("utf-8")).hexdigest()[:12]


def volumes_for(toolchain, workspace):
    key = workspace_key(workspace)
    table = {
        "python": [(f"meow-py-{key}", "/opt/venv", False)],
        "node": [
            (f"meow-node-{key}", "/workspace/node_modules", True),
            ("meow-cache-npm", "/cache/npm", True),
        ],
        "maven": [("meow-cache-m2", "/cache/m2", True)],
        "rust": [
            ("meow-cache-cargo", "/cache/cargo", True),
            (f"meow-rust-target-{key}", "/target", True),
        ],
        "go": [("meow-cache-go", "/cache/go", True)],
    }
    return table[toolchain]


def env_for(toolchain, network):
    env = {"HOME": "/tmp"}
    if toolchain == "python":
        env.update({"PIP_DISABLE_PIP_VERSION_CHECK": "1", "VIRTUAL_ENV": "/opt/venv"})
    elif toolchain == "node":
        env.update({"npm_config_cache": "/cache/npm", "npm_config_update_notifier": "false"})
    elif toolchain == "maven":
        args = "-Dmaven.repo.local=/cache/m2" + ("" if network else " -o")
        env.update({"MAVEN_CONFIG": "/tmp/.m2", "MAVEN_ARGS": args})
    elif toolchain == "rust":
        env.update({"CARGO_HOME": "/cache/cargo", "CARGO_TARGET_DIR": "/target"})
        if not network:
            env["CARGO_NET_OFFLINE"] = "true"
    elif toolchain == "go":
        env.update({
            "GOPATH": "/cache/go",
            "GOMODCACHE": "/cache/go/pkg/mod",
            "GOCACHE": "/cache/go/build",
            "GOFLAGS": "-buildvcs=false",
        })
        if not network:
            env["GOPROXY"] = "off"
    return env


def _words(args):
    words = []
    for arg in args:
        if arg == "--":
            break
        if not arg.startswith("-"):
            words.append(arg)
    return words


def needs_network(parts):
    mode = config.SANDBOX_NETWORK
    if mode == "on":
        return True
    if mode == "off":
        return False
    program, args = parts[0], parts[1:]
    words = _words(args)
    if program == "pip":
        return words[:1] == ["install"]
    if program == "python":
        if "-m" in args:
            rest = args[args.index("-m") + 1:]
            return rest[:1] == ["pip"] and _words(rest[1:])[:1] == ["install"]
        return False
    if program == "npm":
        return bool(words) and words[0] in NPM_NETWORK_COMMANDS
    if program == "mvn":
        return any(arg.startswith("dependency:") for arg in args)
    if program == "cargo":
        return bool(words) and words[0] in CARGO_NETWORK_COMMANDS
    if program == "go":
        return words[:1] == ["get"] or words[:2] in (["mod", "download"], ["mod", "tidy"])
    return False


def _docker(docker, args, timeout=120, input=None):
    kwargs = {"capture_output": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout}
    if input is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = input
    return subprocess.run([docker, *args], **kwargs)


def ensure_image(docker, toolchain):
    image = image_name(toolchain)
    if _docker(docker, ["image", "inspect", image]).returncode == 0:
        return image
    try:
        built = _docker(docker, ["build", "-t", image, "-"], timeout=1800, input=DOCKERFILES[toolchain])
    except subprocess.TimeoutExpired:
        raise SandboxError(f"Building the {toolchain} sandbox image timed out")
    if built.returncode != 0:
        raise SandboxError(f"Could not build the {toolchain} sandbox image:\n{(built.stderr or '')[-2000:]}")
    return image


def ensure_volume(docker, name, image):
    if _docker(docker, ["volume", "inspect", name]).returncode == 0:
        return
    created = _docker(docker, ["volume", "create", name])
    if created.returncode != 0:
        raise SandboxError(f"Could not create Docker volume {name}: {created.stderr}")
    prepared = _docker(docker, [
        "run", "--rm", "--user", "0", "--network", "none",
        "-v", f"{name}:/data",
        "--entrypoint", "chown",
        image, "-R", "1000:1000", "/data",
    ])
    if prepared.returncode != 0:
        _docker(docker, ["volume", "rm", "-f", name])
        raise SandboxError(f"Could not prepare Docker volume {name}: {prepared.stderr}")


_SKIP_DIRS = {"node_modules", "venv", ".venv", "__pycache__"}
_empty_dir = None


def _empty_stand_ins():
    """An empty file and an empty directory (outside the workspace) to mount over protected paths."""
    global _empty_dir
    if _empty_dir is None or not Path(_empty_dir).is_dir():
        _empty_dir = tempfile.mkdtemp(prefix="meow-empty-")
    file_path = Path(_empty_dir) / "empty_file"
    dir_path = Path(_empty_dir) / "empty_dir"
    file_path.touch()
    dir_path.mkdir(exist_ok=True)
    return str(file_path), str(dir_path)


def protected_paths(workspace):
    """Workspace-relative paths the file tools refuse to touch (.env, keys, .git ...).
    Returns [(relative_posix_path, is_dir)]."""
    workspace = Path(workspace)
    found = []
    for root, dirs, files in os.walk(workspace):
        keep = []
        for d in dirs:
            rel = (Path(root) / d).relative_to(workspace)
            if d.lower() in SENSITIVE_DIRS:
                found.append((rel.as_posix(), True))
            elif d not in _SKIP_DIRS:
                keep.append(d)
        dirs[:] = keep
        for f in files:
            rel = (Path(root) / f).relative_to(workspace)
            if check_path(rel):
                found.append((rel.as_posix(), False))
    return found


def protected_mounts(workspace):
    """docker -v arguments that hide protected paths from the container.
    The container still sees a file or folder of that name, but it is empty, so a script it runs
    cannot print or copy .env, private keys or .git. Only paths that already exist are covered."""
    paths = protected_paths(workspace)
    if not paths:
        return []
    empty_file, empty_dir = _empty_stand_ins()
    args = []
    for rel, is_dir in paths:
        args += ["-v", f"{empty_dir if is_dir else empty_file}:/workspace/{rel}:ro"]
    return args


def build_command(workspace, parts, name, toolchain, image, network):
    command = [
        "docker", "run", "--rm",
        "--name", name,
        "--pull", "never",
        "--network", "bridge" if network else "none",
        "--memory", config.SANDBOX_MEMORY,
        "--memory-swap", config.SANDBOX_MEMORY,
        "--cpus", config.SANDBOX_CPUS,
        "--pids-limit", config.SANDBOX_PIDS,
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--read-only",
        "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=1g",
        "-v", f"{workspace}:/workspace",
        "-w", "/workspace",
    ]
    command += protected_mounts(workspace)
    for volume, path, _ in volumes_for(toolchain, workspace):
        command += ["-v", f"{volume}:{path}"]
    for key, value in env_for(toolchain, network).items():
        command += ["-e", f"{key}={value}"]
    command.append(image)
    command.extend(parts)
    return command


def run_in_container(workspace, parts, timeout=None):
    docker = shutil.which("docker")
    if docker is None:
        raise SandboxError("Docker was not found on PATH. Install Docker Desktop and make sure it is running.")
    toolchain = toolchain_for(parts[0])
    network = needs_network(parts)
    image = ensure_image(docker, toolchain)
    for volume, _, prepare in volumes_for(toolchain, workspace):
        if prepare:
            ensure_volume(docker, volume, image)
    if timeout is None:
        timeout = 600 if network else 180
    name = f"meow-{uuid.uuid4().hex[:12]}"
    command = build_command(workspace, parts, name, toolchain, image, network)
    command[0] = docker
    try:
        return subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        try:
            subprocess.run([docker, "kill", name], capture_output=True, timeout=30)
        except Exception:
            pass
        raise