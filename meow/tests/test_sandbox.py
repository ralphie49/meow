import os
import shutil
import subprocess
import time

import pytest

import config
import sandbox


class FakeDocker:
    def __init__(self):
        self.calls = []
        self.kwargs = []
        self.handler = self.ok

    @staticmethod
    def ok(cmd, kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def run(self, cmd, **kwargs):
        self.calls.append(cmd)
        self.kwargs.append(kwargs)
        return self.handler(cmd, kwargs)

    def verbs(self):
        return [" ".join(c[1:3]) for c in self.calls]


@pytest.fixture
def fake_docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr("sandbox.shutil.which", lambda name: "docker")
    monkeypatch.setattr("sandbox.subprocess.run", fake.run)
    monkeypatch.setattr(config, "SANDBOX_NETWORK", "installs")
    return fake


def option(cmd, flag):
    return cmd[cmd.index(flag) + 1]


def values(cmd, flag):
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == flag]


@pytest.mark.parametrize("program, expected", [
    ("python", "python"), ("pytest", "python"), ("pip", "python"),
    ("npm", "node"), ("node", "node"),
    ("mvn", "maven"), ("cargo", "rust"), ("go", "go"),
])
def test_toolchain_for_known_programs(program, expected):
    assert sandbox.toolchain_for(program) == expected


def test_toolchain_for_unknown_program_raises():
    with pytest.raises(sandbox.SandboxError):
        sandbox.toolchain_for("echo")


@pytest.mark.parametrize("parts, expected", [
    (["pip", "install", "x"], True),
    (["pip", "-q", "install", "x"], True),
    (["pip", "list"], False),
    (["python", "-m", "pip", "install", "x"], True),
    (["python", "-m", "pytest"], False),
    (["python", "script.py"], False),
    (["pytest"], False),
    (["npm", "install"], True),
    (["npm", "ci"], True),
    (["npm", "test"], False),
    (["npm", "run", "build"], False),
    (["npm", "test", "--", "install"], False),
    (["mvn", "dependency:go-offline"], True),
    (["mvn", "test"], False),
    (["cargo", "fetch"], True),
    (["cargo", "test"], False),
    (["go", "mod", "download"], True),
    (["go", "get", "example.com/x"], True),
    (["go", "test", "./..."], False),
])
def test_needs_network_only_for_dependency_installs(fake_docker, parts, expected):
    assert sandbox.needs_network(parts) is expected


def test_needs_network_always_when_mode_is_on(fake_docker, monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_NETWORK", "on")
    assert sandbox.needs_network(["pytest"]) is True


def test_needs_network_never_when_mode_is_off(fake_docker, monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_NETWORK", "off")
    assert sandbox.needs_network(["pip", "install", "x"]) is False


def test_workspace_key_is_stable_and_distinct():
    assert sandbox.workspace_key("/a/b") == sandbox.workspace_key("/a/b")
    assert sandbox.workspace_key("/a/b") != sandbox.workspace_key("/a/c")


def test_workspace_key_ignores_case():
    assert sandbox.workspace_key(r"C:\Users\Me\App") == sandbox.workspace_key(r"c:\users\me\app")


def test_image_names_differ_per_toolchain_and_carry_a_version():
    names = {sandbox.image_name(t) for t in sandbox.DOCKERFILES}
    assert len(names) == len(sandbox.DOCKERFILES)
    assert all(n.startswith("meow-") and ":" in n for n in names)


def test_every_program_maps_to_a_known_toolchain():
    assert set(sandbox.PROGRAM_TOOLCHAINS.values()) <= set(sandbox.DOCKERFILES)


def build(tmp_path, parts=("pytest",), toolchain="python", network=False, image="img:1"):
    return sandbox.build_command(tmp_path, list(parts), "meow-test", toolchain, image, network)


def test_build_command_isolates_the_container(tmp_path):
    cmd = build(tmp_path)

    assert cmd[:3] == ["docker", "run", "--rm"]
    assert option(cmd, "--pull") == "never"
    assert option(cmd, "--cap-drop") == "ALL"
    assert option(cmd, "--security-opt") == "no-new-privileges"
    assert "--read-only" in cmd
    assert option(cmd, "--name") == "meow-test"
    assert "--user" not in cmd


def test_build_command_network_is_off_by_default_and_on_for_installs(tmp_path):
    assert option(build(tmp_path, network=False), "--network") == "none"
    assert option(build(tmp_path, network=True), "--network") == "bridge"


def test_build_command_tmpfs_allows_exec_for_compilers(tmp_path):
    tmpfs = option(build(tmp_path), "--tmpfs")
    assert tmpfs.startswith("/tmp:") and "exec" in tmpfs.split(":")[1].split(",")


def test_build_command_applies_resource_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_MEMORY", "256m")
    monkeypatch.setattr(config, "SANDBOX_CPUS", "3")
    monkeypatch.setattr(config, "SANDBOX_PIDS", "64")

    cmd = build(tmp_path)

    assert option(cmd, "--memory") == "256m"
    assert option(cmd, "--memory-swap") == "256m"
    assert option(cmd, "--cpus") == "3"
    assert option(cmd, "--pids-limit") == "64"


def test_build_command_mounts_workspace_and_python_environment(tmp_path):
    cmd = build(tmp_path)
    key = sandbox.workspace_key(tmp_path)

    mounts = values(cmd, "-v")
    assert f"{tmp_path}:/workspace" in mounts
    assert f"meow-py-{key}:/opt/venv" in mounts
    assert option(cmd, "-w") == "/workspace"


def test_docker_workspace_path_maps_container_workspace_to_windows_host(monkeypatch, tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_ROOT", tmp_path)
    monkeypatch.setattr(config, "WORKSPACE_HOST_PATH", r"C:\Users\meow")

    assert sandbox._docker_workspace_path(workspace) == "/run/desktop/mnt/host/c/Users/meow/project"


def test_protected_mounts_use_daemon_accessible_sources_in_compose(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".env").write_text("secret", encoding="utf-8")
    monkeypatch.setattr(config, "WORKSPACE_HOST_PATH", r"C:\Users\meow")

    mounts = sandbox.protected_mounts(tmp_path)

    assert ["--mount", "type=volume,source=meow-empty-protected,target=/workspace/.git,readonly"] == mounts[:2]
    assert ["--mount", "type=bind,source=/dev/null,target=/workspace/.env,readonly"] == mounts[2:]


def test_build_command_keeps_node_modules_in_a_volume(tmp_path):
    cmd = build(tmp_path, parts=("npm", "test"), toolchain="node")
    key = sandbox.workspace_key(tmp_path)

    mounts = values(cmd, "-v")
    assert f"meow-node-{key}:/workspace/node_modules" in mounts
    assert "meow-cache-npm:/cache/npm" in mounts


def test_build_command_passes_no_host_environment(tmp_path):
    cmd = build(tmp_path)

    assert "--env-file" not in cmd
    names = {e.split("=")[0] for e in values(cmd, "-e")}
    assert names == {"HOME", "PIP_DISABLE_PIP_VERSION_CHECK", "VIRTUAL_ENV"}


def test_build_command_puts_image_then_program_last(tmp_path):
    cmd = build(tmp_path, parts=("pytest", "-k", "a b"), image="my-image:9")
    assert cmd[-4:] == ["my-image:9", "pytest", "-k", "a b"]


def test_maven_is_offline_unless_network_is_allowed():
    assert "-o" in sandbox.env_for("maven", False)["MAVEN_ARGS"].split()
    assert "-o" not in sandbox.env_for("maven", True)["MAVEN_ARGS"].split()


def test_cargo_is_offline_unless_network_is_allowed():
    assert sandbox.env_for("rust", False)["CARGO_NET_OFFLINE"] == "true"
    assert "CARGO_NET_OFFLINE" not in sandbox.env_for("rust", True)


def test_go_proxy_is_off_unless_network_is_allowed():
    assert sandbox.env_for("go", False)["GOPROXY"] == "off"
    assert "GOPROXY" not in sandbox.env_for("go", True)


def test_ensure_image_skips_build_when_image_exists(fake_docker):
    image = sandbox.ensure_image("docker", "python")

    assert image == sandbox.image_name("python")
    assert fake_docker.verbs() == ["image inspect"]


def test_ensure_image_builds_from_stdin_when_missing(fake_docker):
    def handler(cmd, kwargs):
        code = 1 if cmd[1:3] == ["image", "inspect"] else 0
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="")

    fake_docker.handler = handler

    sandbox.ensure_image("docker", "node")

    build_call = fake_docker.calls[-1]
    assert build_call[1] == "build"
    assert build_call[-1] == "-"
    assert fake_docker.kwargs[-1]["input"] == sandbox.DOCKERFILES["node"]


def test_ensure_image_reports_build_failure(fake_docker):
    def handler(cmd, kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="daemon not running")

    fake_docker.handler = handler

    with pytest.raises(sandbox.SandboxError) as exc:
        sandbox.ensure_image("docker", "python")
    assert "daemon not running" in str(exc.value)


def test_ensure_image_reports_build_timeout(fake_docker):
    def handler(cmd, kwargs):
        if cmd[1] == "build":
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    fake_docker.handler = handler

    with pytest.raises(sandbox.SandboxError):
        sandbox.ensure_image("docker", "python")


def test_ensure_volume_does_nothing_when_volume_exists(fake_docker):
    sandbox.ensure_volume("docker", "vol", "img")
    assert fake_docker.verbs() == ["volume inspect"]


def test_ensure_volume_creates_and_hands_ownership_to_the_sandbox_user(fake_docker):
    def handler(cmd, kwargs):
        code = 1 if cmd[1:3] == ["volume", "inspect"] else 0
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="")

    fake_docker.handler = handler

    sandbox.ensure_volume("docker", "vol", "img")

    assert fake_docker.verbs() == ["volume inspect", "volume create", "run --rm"]
    chown = fake_docker.calls[-1]
    assert option(chown, "--user") == "0"
    assert option(chown, "--entrypoint") == "chown"
    assert chown[-3:] == ["-R", "1000:1000", "/data"]


def test_ensure_volume_removes_volume_when_ownership_fails(fake_docker):
    def handler(cmd, kwargs):
        if cmd[1:3] == ["volume", "inspect"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")
        if cmd[1] == "run":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="denied")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    fake_docker.handler = handler

    with pytest.raises(sandbox.SandboxError):
        sandbox.ensure_volume("docker", "vol", "img")
    assert fake_docker.calls[-1][1:3] == ["volume", "rm"]


def test_run_in_container_requires_docker(tmp_path, monkeypatch):
    monkeypatch.setattr("sandbox.shutil.which", lambda name: None)

    with pytest.raises(sandbox.SandboxError):
        sandbox.run_in_container(tmp_path, ["pytest"])


def test_run_in_container_rejects_unknown_program_without_touching_docker(tmp_path, fake_docker):
    with pytest.raises(sandbox.SandboxError):
        sandbox.run_in_container(tmp_path, ["echo", "hi"])
    assert fake_docker.calls == []


def test_run_in_container_runs_tests_offline_with_short_timeout(tmp_path, fake_docker):
    sandbox.run_in_container(tmp_path, ["pytest", "tests/"])

    final = fake_docker.calls[-1]
    assert final[0] == "docker"
    assert option(final, "--network") == "none"
    assert final[-2:] == ["pytest", "tests/"]
    assert fake_docker.kwargs[-1]["timeout"] == 180
    assert fake_docker.kwargs[-1]["stdin"] == subprocess.DEVNULL


def test_run_in_container_gives_installs_network_and_longer_timeout(tmp_path, fake_docker):
    sandbox.run_in_container(tmp_path, ["pip", "install", "-r", "requirements.txt"])

    final = fake_docker.calls[-1]
    assert option(final, "--network") == "bridge"
    assert fake_docker.kwargs[-1]["timeout"] == 600


def test_eval_deadline_caps_container_command_timeout(tmp_path, fake_docker):
    token = sandbox.eval_deadline.set(time.monotonic() + 5)
    try:
        sandbox.run_in_container(tmp_path, ["pytest", "tests/"])
    finally:
        sandbox.eval_deadline.reset(token)

    assert 0 < fake_docker.kwargs[-1]["timeout"] <= 5


def test_expired_eval_deadline_stops_before_starting_a_container(tmp_path, fake_docker):
    token = sandbox.eval_deadline.set(time.monotonic() - 1)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            sandbox.run_in_container(tmp_path, ["pytest"])
    finally:
        sandbox.eval_deadline.reset(token)

    assert fake_docker.calls == []


def test_run_in_container_prepares_node_volumes_first(tmp_path, fake_docker):
    sandbox.run_in_container(tmp_path, ["npm", "test"])

    assert fake_docker.verbs() == ["image inspect", "volume inspect", "volume inspect", "run --rm"]


def test_run_in_container_kills_container_on_timeout(tmp_path, fake_docker):
    def handler(cmd, kwargs):
        if cmd[1] == "run" and "--name" in cmd:
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    fake_docker.handler = handler

    with pytest.raises(subprocess.TimeoutExpired):
        sandbox.run_in_container(tmp_path, ["pytest"], timeout=1)

    run_call = next(c for c in fake_docker.calls if c[1] == "run")
    name = option(run_call, "--name")
    assert fake_docker.calls[-1] == ["docker", "kill", name]


docker_tests = pytest.mark.skipif(
    not os.getenv("MEOW_DOCKER_TESTS") or shutil.which("docker") is None,
    reason="set MEOW_DOCKER_TESTS=1 with Docker running to run these",
)


@docker_tests
def test_container_runs_python_and_sees_workspace(tmp_path):
    (tmp_path / "hello.txt").write_text("hi")
    result = sandbox.run_in_container(
        tmp_path, ["python", "-c", "print(open('hello.txt').read())"])
    assert result.returncode == 0
    assert "hi" in result.stdout


@docker_tests
def test_container_runs_pytest(tmp_path):
    (tmp_path / "test_x.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    result = sandbox.run_in_container(tmp_path, ["pytest"])
    assert result.returncode == 0
    assert "1 passed" in result.stdout


@docker_tests
def test_container_has_no_network_for_normal_commands(tmp_path):
    code = "import urllib.request; urllib.request.urlopen('http://example.com', timeout=5)"
    result = sandbox.run_in_container(tmp_path, ["python", "-c", code])
    assert result.returncode != 0


@docker_tests
def test_container_does_not_see_host_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "should-not-leak")
    result = sandbox.run_in_container(
        tmp_path, ["python", "-c", "import os; print(os.getenv('NVIDIA_API_KEY'))"])
    assert "should-not-leak" not in result.stdout
    assert "None" in result.stdout