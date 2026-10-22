"""An MCP server that reports what the process running it can and cannot do.

Used only by tests/test_mcp_sandbox_docker.py. It is baked into a Docker image and started through
Meow's sandbox, so every answer describes the sandbox, not your machine. Run on the host it would
describe the host, which is why it is never started outside Docker by those tests."""
import os
import socket

try:                                                   # mcp 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:                                    # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

server = Server("probe")


@server.tool()
def who_am_i() -> str:
    """Report the numeric user id and group id this server runs as."""
    return f"uid={os.getuid()} gid={os.getgid()}"


@server.tool()
def capabilities() -> str:
    """Report the effective Linux capability mask (all zeros means every capability was dropped)."""
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("CapEff:"):
                return line.strip()
    return "CapEff: unknown"


@server.tool()
def try_network() -> str:
    """Try to open a TCP connection to the internet and say what happened."""
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=3).close()
        return "connected"
    except OSError as e:
        return f"blocked: {e}"


@server.tool()
def try_write(path: str) -> str:
    """Try to create a file at the given path and say what happened."""
    try:
        with open(path, "w") as f:
            f.write("x")
        return "written"
    except OSError as e:
        return f"blocked: {e}"


@server.tool()
def try_read(path: str) -> str:
    """Say whether a path exists inside this server's filesystem."""
    return f"found: {os.path.getsize(path)} bytes" if os.path.exists(path) else "not found"


@server.tool()
def list_dir(path: str) -> str:
    """List a directory inside this server's filesystem."""
    try:
        return ",".join(sorted(os.listdir(path))) or "(empty)"
    except OSError as e:
        return f"blocked: {e}"


@server.tool()
def secret_state(name: str) -> str:
    """Say whether an environment variable is set, and how long its value is (never the value)."""
    value = os.environ.get(name)
    return "unset" if value is None else f"set, length {len(value)}"


@server.tool()
def limits() -> str:
    """Report the memory and process limits of this container (cgroup v2, then v1)."""
    def read(*paths):
        for p in paths:
            try:
                return open(p).read().strip()
            except OSError:
                continue
        return "unknown"
    memory = read("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")
    pids = read("/sys/fs/cgroup/pids.max", "/sys/fs/cgroup/pids/pids.max")
    return f"memory={memory} pids={pids}"


if __name__ == "__main__":
    server.run()