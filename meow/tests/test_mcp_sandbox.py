"""Running an MCP server inside Docker. There is no Docker in the tests: the arguments are checked as plain
data, "Docker is missing" must fail closed, and a stand-in `docker` program proves the plumbing end to end."""
import json
import os
import stat
import sys
from pathlib import Path

import config
import mcp_client
import pytest
from mcp_client import ConfigError, McpManager, load_config, sandbox_args

FAKE_SERVER = str(Path(__file__).parent / "fake_mcp_server.py")


def cfg(tmp_path, **server):
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps({"servers": {"s": {"command": "python", "args": ["-m", "srv"], **server}}}))
    return load_config(p)["s"]


# ---------- configuration ----------

def test_a_sandbox_is_optional_and_off_by_default(tmp_path):
    assert cfg(tmp_path)["sandbox"] is None


def test_a_sandbox_gets_safe_defaults(tmp_path):
    assert cfg(tmp_path, sandbox={"image": "meow-mcp-x"})["sandbox"] == {"image": "meow-mcp-x", "network": False}


def test_limits_are_kept_as_text(tmp_path):
    box = cfg(tmp_path, sandbox={"image": "i", "network": True, "memory": "512m", "cpus": 1, "pids": 64})["sandbox"]
    assert box == {"image": "i", "network": True, "memory": "512m", "cpus": "1", "pids": "64"}


@pytest.mark.parametrize("sandbox, why", [
    ("meow-mcp-x", "must be an object"),
    ({}, "needs an \"image\""),
    ({"image": ""}, "needs an \"image\""),
    ({"image": "   "}, "needs an \"image\""),
    ({"image": "--privileged"}, "needs an \"image\""),
    ({"image": "a b"}, "needs an \"image\""),
    ({"image": 5}, "needs an \"image\""),
    ({"image": "i", "network": "yes"}, "network"),
    ({"image": "i", "memory": "--privileged"}, "not a valid limit"),
    ({"image": "i", "cpus": ""}, "not a valid limit"),
    ({"image": "i", "pids": True}, "not a valid limit"),
    ({"image": "i", "volumes": ["/:/host"]}, "unknown sandbox setting"),
    ({"image": "i", "privileged": True}, "unknown sandbox setting"),
])
def test_a_bad_sandbox_entry_is_refused(tmp_path, sandbox, why):
    with pytest.raises(ConfigError, match=why):
        cfg(tmp_path, sandbox=sandbox)


def test_a_working_directory_cannot_be_combined_with_a_sandbox(tmp_path):
    with pytest.raises(ConfigError, match="cwd"):
        cfg(tmp_path, cwd="C:/work", sandbox={"image": "i"})


def test_environment_names_must_be_usable_with_docker(tmp_path):
    with pytest.raises(ConfigError, match="environment variable name"):
        cfg(tmp_path, env={"BAD NAME": "1"}, sandbox={"image": "i"})
    assert cfg(tmp_path, env={"GOOD_NAME": "1"}, sandbox={"image": "i"})["env"] == {"GOOD_NAME": "1"}


# ---------- the docker arguments ----------

def args_for(tmp_path, **server):
    spec = cfg(tmp_path, **server)
    return sandbox_args("s", spec)


def test_the_server_is_locked_down(tmp_path):
    a = args_for(tmp_path, sandbox={"image": "meow-mcp-x"})
    pairs = {a[i]: a[i + 1] for i in range(len(a) - 1)}
    assert a[:2] == ["run", "--rm"] and "-i" in a and "--init" in a
    assert pairs["--network"] == "none"
    assert pairs["--cap-drop"] == "ALL" and pairs["--security-opt"] == "no-new-privileges"
    assert "--read-only" in a and pairs["--user"] == "1000:1000" and pairs["--pull"] == "never"
    assert pairs["--memory"] == pairs["--memory-swap"] == config.SANDBOX_MEMORY
    assert pairs["--cpus"] == config.SANDBOX_CPUS and pairs["--pids-limit"] == config.SANDBOX_PIDS


def test_no_workspace_and_no_privileges_are_ever_handed_to_the_server(tmp_path):
    a = args_for(tmp_path, sandbox={"image": "meow-mcp-x", "network": True})
    for forbidden in ("-v", "--volume", "--mount", "--privileged", "--cap-add", "--device", "--pid", "--ipc", "--userns"):
        assert forbidden not in a


def test_the_network_is_off_unless_asked_for(tmp_path):
    assert "none" in args_for(tmp_path, sandbox={"image": "i"})
    on = args_for(tmp_path, sandbox={"image": "i", "network": True})
    assert on[on.index("--network") + 1] == "bridge"


def test_the_image_and_the_command_come_last_so_nothing_after_them_is_a_docker_option(tmp_path):
    a = args_for(tmp_path, sandbox={"image": "meow-mcp-x"})
    assert a[-4:] == ["meow-mcp-x", "python", "-m", "srv"]


def test_limits_from_the_config_win_over_the_defaults(tmp_path):
    a = args_for(tmp_path, sandbox={"image": "i", "memory": "256m", "cpus": "0.5", "pids": "32"})
    assert a[a.index("--memory") + 1] == "256m" and a[a.index("--cpus") + 1] == "0.5"
    assert a[a.index("--pids-limit") + 1] == "32"


def test_secrets_are_passed_by_name_never_by_value(tmp_path):
    a = args_for(tmp_path, env={"API_TOKEN": "s3cret-value"}, sandbox={"image": "i"})
    assert "API_TOKEN" in a and not any("s3cret-value" in x for x in a)
    assert a[a.index("API_TOKEN") - 1] == "-e"


def test_each_start_gets_its_own_container_name(tmp_path):
    spec = cfg(tmp_path, sandbox={"image": "i"})
    names = {sandbox_args("s", spec)[sandbox_args("s", spec).index("--name") + 1] for _ in range(5)}
    assert len(names) > 1 and all(n.startswith("meow-mcp-s-") for n in names)


# ---------- Docker missing: fail closed ----------

def test_without_docker_the_server_is_not_started_at_all(tmp_path, monkeypatch):
    marker = tmp_path / "server_ran"
    monkeypatch.setattr(mcp_client.shutil, "which", lambda name: None)
    spec = {"command": sys.executable, "args": ["-c", f"open(r'{marker}', 'w').write('x')"], "env": {}, "cwd": None,
            "tools": None, "quarantine": False, "sandbox": {"image": "i", "network": False}}
    m = McpManager({"boxed": spec}, connect_timeout=5)
    m.start()
    assert not marker.exists()                               # it did not run on the host
    assert m.tool_schemas() == []
    assert "NOT started outside the sandbox" in m.errors["boxed"]
    m.close()


# ---------- the whole path, with a stand-in docker program ----------

pytestmark_posix = pytest.mark.skipif(os.name == "nt", reason="the stand-in docker is a POSIX script")


def fake_docker(tmp_path, monkeypatch, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "docker"
    exe.write_text(f"#!{sys.executable}\nimport json, os, sys\n{body}\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return exe


@pytestmark_posix
def test_a_sandboxed_server_is_reached_through_docker(tmp_path, monkeypatch):
    log = tmp_path / "docker_call.json"
    fake_docker(tmp_path, monkeypatch, f'''
open({str(log)!r}, "w").write(json.dumps({{"argv": sys.argv[1:], "secret": os.environ.get("MEOW_TEST_SECRET")}}))
os.execv({sys.executable!r}, [{sys.executable!r}, {FAKE_SERVER!r}])
''')
    spec = {"command": "python", "args": ["server.py"], "env": {"MEOW_TEST_SECRET": "s3cret"}, "cwd": None,
            "tools": ["echo"], "quarantine": False, "sandbox": {"image": "meow-mcp-fake", "network": False}}
    m = McpManager({"fake": spec}, connect_timeout=30, call_timeout=15)
    try:
        assert [t["function"]["name"] for t in m.tool_schemas()] == ["mcp__fake__echo"]
        assert "echo: hi" in m.call("mcp__fake__echo", {"text": "hi"})
    finally:
        m.close()
    seen = json.loads(log.read_text())
    assert seen["argv"][0] == "run" and "meow-mcp-fake" in seen["argv"]
    assert seen["argv"][seen["argv"].index("--network") + 1] == "none"
    assert seen["argv"][-3:] == ["meow-mcp-fake", "python", "server.py"]
    assert "s3cret" not in " ".join(seen["argv"])             # not on the command line ...
    assert seen["secret"] == "s3cret"                         # ... but available to docker, which hands it on


@pytestmark_posix
def test_a_missing_image_explains_itself_instead_of_just_timing_out(tmp_path, monkeypatch):
    fake_docker(tmp_path, monkeypatch, "import time\ntime.sleep(30)")
    spec = {"command": "python", "args": [], "env": {}, "cwd": None, "tools": None, "quarantine": False,
            "sandbox": {"image": "meow-mcp-missing", "network": False}}
    m = McpManager({"boxed": spec}, connect_timeout=1)
    m.start()
    assert "meow-mcp-missing" in m.errors["boxed"] and "already exist locally" in m.errors["boxed"]
    m.close()


def test_a_server_without_a_sandbox_is_started_as_before(tmp_path):
    spec = {"command": sys.executable, "args": [FAKE_SERVER], "env": {}, "cwd": None, "tools": ["echo"],
            "quarantine": False, "sandbox": None}
    m = McpManager({"fake": spec}, connect_timeout=30, call_timeout=15)
    try:
        assert "echo: hi" in m.call("mcp__fake__echo", {"text": "hi"})
    finally:
        m.close()
