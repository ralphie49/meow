"""The MCP server sandbox against REAL Docker.

tests/test_mcp_sandbox.py proves the arguments Meow builds and the fail-closed rule with a stand-in `docker`.
It cannot prove that Docker then enforces those flags. These tests do: they start a probe server inside a real
container through Meow's own McpManager and ask it what it can reach.

Opt in, like the other real-Docker tests:
    $env:MEOW_DOCKER_TESTS = "1"; python -m pytest tests/test_mcp_sandbox_docker.py -v
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from mcp_client import McpManager, load_config

PROBE = Path(__file__).parent / "mcp_probe_server.py"
IMAGE = "meow-mcp-probe"

docker_tests = pytest.mark.skipif(
    not os.getenv("MEOW_DOCKER_TESTS") or shutil.which("docker") is None,
    reason="set MEOW_DOCKER_TESTS=1 with Docker running to run these",
)
pytestmark = docker_tests


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    """Build the probe image (cached after the first run). Meow itself never builds or pulls MCP images."""
    context = tmp_path_factory.mktemp("probe_image")
    shutil.copy(PROBE, context / "mcp_probe_server.py")
    (context / "Dockerfile").write_text(
        "FROM python:3.13-slim\n"
        "RUN pip install --no-cache-dir mcp\n"
        "COPY mcp_probe_server.py /app/mcp_probe_server.py\n")
    built = subprocess.run(["docker", "build", "-t", IMAGE, str(context)],
                           capture_output=True, text=True, timeout=900,
                           encoding="utf-8", errors="replace")
    assert built.returncode == 0, f"image build failed:\n{built.stderr[-2000:]}"
    return IMAGE


@pytest.fixture
def boxed(image, tmp_path):
    """boxed(env=..., network=..., memory=...) -> a started McpManager for the probe, closed after the test.
    The config goes through load_config, so the real validation runs too."""
    made = []

    def make(env=None, **sandbox):
        spec = {"command": "python", "args": ["/app/mcp_probe_server.py"],
                "sandbox": {"image": image, **sandbox}}
        if env:
            spec["env"] = env
        path = tmp_path / f"mcp_{len(made)}.json"
        path.write_text(json.dumps({"servers": {"probe": spec}}))
        manager = McpManager(load_config(path), connect_timeout=90, call_timeout=30)
        made.append(manager)
        return manager

    yield make
    for manager in made:
        manager.close()


def ask(manager, tool, **args):
    return manager.call(f"mcp__probe__{tool}", args)


# ---------- it works at all ----------

def test_all_probe_tools_are_exposed_through_docker(boxed):
    m = boxed()
    names = {t["function"]["name"] for t in m.tool_schemas()}
    assert m.errors == {}, m.errors
    assert {"mcp__probe__who_am_i", "mcp__probe__try_network", "mcp__probe__try_write"} <= names


def test_a_result_comes_back_marked_as_external_output(boxed):
    out = ask(boxed(), "who_am_i")
    assert out.startswith("[Output of external tool probe/who_am_i")
    assert "uid=1000" in out


# ---------- the isolation Docker must enforce ----------

def test_the_server_does_not_run_as_root(boxed):
    out = ask(boxed(), "who_am_i")
    assert "uid=1000 gid=1000" in out and "uid=0" not in out


def test_every_capability_is_dropped(boxed):
    assert "CapEff:\t0000000000000000" in ask(boxed(), "capabilities")


def test_without_network_the_internet_is_unreachable(boxed):
    out = ask(boxed(network=False), "try_network")
    assert "blocked" in out and "connected" not in out.split("\n", 1)[1]


def test_with_network_true_the_same_call_is_not_cut_off_by_docker(boxed):
    # Needs a host with some connectivity. The point is only that "network": true changes the outcome:
    # with --network none the error is "Network is unreachable"; on a normal bridge it is a connection or a timeout.
    out = ask(boxed(network=True), "try_network")
    assert "unreachable" not in out.lower()


def test_the_root_filesystem_is_read_only(boxed):
    m = boxed()
    assert "blocked" in ask(m, "try_write", path="/app/pwned.txt")
    assert "blocked" in ask(m, "try_write", path="/etc/pwned.txt")


def test_tmp_is_the_only_writable_place(boxed):
    assert "written" in ask(boxed(), "try_write", path="/tmp/ok.txt").split("\n", 1)[1]


def test_the_host_project_and_host_files_are_not_visible(boxed, tmp_path):
    secret = tmp_path / "host_secret.txt"
    secret.write_text("only on the host")
    m = boxed()
    assert "not found" in ask(m, "try_read", path=str(secret))
    assert "not found" in ask(m, "try_read", path="/workspace")
    listing = ask(m, "list_dir", path="/app")
    assert "mcp_probe_server.py" in listing
    assert "host_secret" not in listing


def test_memory_and_process_limits_are_applied(boxed):
    out = ask(boxed(memory="64m", pids="64"), "limits")
    assert "memory=67108864" in out      # 64 MiB, as the cgroup reports it
    assert "pids=64" in out


# ---------- secrets ----------

def test_an_env_secret_reaches_the_server_without_its_value_being_shown(boxed):
    out = ask(boxed(env={"MEOW_PROBE_SECRET": "s3cret-value"}), "secret_state", name="MEOW_PROBE_SECRET")
    assert "set, length 12" in out
    assert "s3cret-value" not in out


def test_an_env_var_that_was_not_configured_is_not_visible(boxed, monkeypatch):
    monkeypatch.setenv("MEOW_PROBE_LEAK", "host-only")
    assert "unset" in ask(boxed(), "secret_state", name="MEOW_PROBE_LEAK")


# ---------- failure and cleanup ----------

def test_a_missing_image_gives_an_error_and_no_tools(boxed, tmp_path):
    path = tmp_path / "missing.json"
    path.write_text(json.dumps({"servers": {"probe": {
        "command": "python", "args": ["x.py"], "sandbox": {"image": "meow-mcp-does-not-exist"}}}}))
    m = McpManager(load_config(path), connect_timeout=30)
    try:
        assert m.tool_schemas() == []
        assert "probe" in m.errors
    finally:
        m.close()


def test_the_container_is_gone_after_close(boxed):
    m = boxed()
    ask(m, "who_am_i")
    m.close()
    for _ in range(20):                  # up to about 10 seconds for Docker to remove it
        left = subprocess.run(["docker", "ps", "-a", "--filter", "name=meow-mcp-probe", "-q"],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout.split()
        if not left:
            return
        time.sleep(0.5)
    pytest.fail(f"container(s) still present after close: {left}")