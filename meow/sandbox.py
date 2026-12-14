import hashlib
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from pathlib import PureWindowsPath

import config
import toolchains
from guardrails import SENSITIVE_DIRS, check_path


class SandboxError(Exception):
    pass


eval_deadline = ContextVar("meow_sandbox_eval_deadline", default=None)


def _bounded_timeout(timeout):
    deadline = eval_deadline.get()
    if deadline is None:
        return timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired("eval deadline", 0)
    return min(timeout, remaining) if timeout is not None else remaining


# The languages themselves (images, volumes, environment, network rules) are described in toolchains.py.
# These names stay so the rest of Meow and the tests keep working.
DOCKERFILES = toolchains.dockerfiles()
PROGRAM_TOOLCHAINS = {program: t.name for program, t in toolchains.BY_PROGRAM.items()}
NPM_NETWORK_COMMANDS = toolchains.NPM_NETWORK_COMMANDS
CARGO_NETWORK_COMMANDS = toolchains.CARGO_NETWORK_COMMANDS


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
    return toolchains.TOOLCHAINS[toolchain].volumes(workspace_key(workspace))


def env_for(toolchain, network):
    env = {"HOME": "/tmp"}
    env.update(toolchains.TOOLCHAINS[toolchain].env(network))
    return env


_words = toolchains.words


def needs_network(parts):
    mode = config.SANDBOX_NETWORK
    if mode == "on":
        return True
    if mode == "off":
        return False
    return toolchains.needs_network(parts)


def _docker(docker, args, timeout=120, input=None):
    timeout = _bounded_timeout(timeout)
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
    if config.WORKSPACE_HOST_PATH:
        args = []
        for rel, is_dir in paths:
            target = f"/workspace/{rel}"
            if is_dir:
                args += ["--mount", f"type=volume,source=meow-empty-protected,target={target},readonly"]
            else:
                args += ["--mount", f"type=bind,source=/dev/null,target={target},readonly"]
        return args
    empty_file, empty_dir = _empty_stand_ins()
    args = []
    for rel, is_dir in paths:
        args += ["-v", f"{empty_dir if is_dir else empty_file}:/workspace/{rel}:ro"]
    return args


def _docker_workspace_path(workspace):
    host_root = config.WORKSPACE_HOST_PATH
    workspace_root = config.WORKSPACE_ROOT
    if not host_root or not workspace_root:
        return str(workspace)
    relative = Path(workspace).resolve().relative_to(workspace_root.resolve())
    windows_root = PureWindowsPath(host_root)
    if windows_root.drive:
        parts = windows_root.parts[1:]
        source = f"/run/desktop/mnt/host/{windows_root.drive[0].lower()}"
        if parts:
            source += "/" + "/".join(parts)
    else:
        source = str(Path(host_root).resolve())
    if relative.parts:
        source = source.rstrip("/") + "/" + "/".join(relative.parts)
    return source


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
        "-v", f"{_docker_workspace_path(workspace)}:/workspace",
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
    if config.WORKSPACE_HOST_PATH and any(is_dir for _, is_dir in protected_paths(workspace)):
        ensure_volume(docker, "meow-empty-protected", image)
    if timeout is None:
        timeout = 600 if network else 180
    timeout = _bounded_timeout(timeout)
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