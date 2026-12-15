# Meow

Meow is an AI coding assistant with a VS Code chat extension and a local
FastAPI service. It can discuss code, inspect a workspace, propose and apply
changes through guarded tools, run selected checks in disposable Docker
containers, and use optional external MCP tools.

Meow is an actively developed project, not a claim of feature parity with
commercial coding assistants. The model's output quality depends on the
configured provider and model.

## What it does

- **Chat in VS Code:** a chat panel with persistent sessions and streaming
  responses.
- **Attach context:** attach text files or a folder from the chat panel. Reads
  are bounded; credentials, likely secrets, binary files, invalid UTF-8, and
  out-of-folder symlinks are rejected.
- **Understand code:** explain selected code, review it, plan a task, search the
  workspace, and build a bounded local dependency graph.
- **Make guarded changes:** read and edit workspace files, inspect diffs, and
  request approval for commands and other consequential tool actions.
- **Verify work:** run supported test commands in disposable, resource-limited
  containers; the agent has verification and final-response safeguards.
- **Keep project state:** SQLite-backed sessions, usage records, approvals, and
  workspace checkpoints.
- **Use MCP tools (optional):** connect to configured stdio MCP servers.
  External tool calls require approval.
- **Track usage:** inspect token usage and, when rates are configured, an
  estimated cost.

## How it fits together

```text
VS Code extension
       |
       | HTTP / streamed responses
       v
Local FastAPI service  ------> configured model provider
       |
       +---- workspace tools, policy and approvals
       |
       +---- Docker command sandboxes
       |
       +---- SQLite session and usage store
       |
       +---- optional stdio MCP servers
```

The extension is in [`meow/meow`](./meow/meow). The Python API, agent
orchestrator, guardrails, sandboxing, and SQLite persistence are in
[`meow`](./meow). Evaluation cases and their runner are in
[`meow/evals`](./meow/evals).

## Requirements

- Windows, macOS, or Linux
- Python 3.10 or later
- Docker Desktop or Docker Engine for agent command sandboxes
- An API key for a supported model provider: NVIDIA (the default) or OpenAI
- Node.js and npm if you want to test the VS Code extension
- VS Code to use the extension

The API can start without Docker, but command execution and Docker-isolated MCP
servers need a working Docker installation. Meow does not provide a model; API
requests are sent to the configured provider.

## Quick start on Windows

Run these commands from the repository root in PowerShell. Create and activate
a virtual environment, install the Python dependencies, set your provider key,
and launch the API:

```powershell
Set-Location C:\path\to\meow
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:NVIDIA_API_KEY = "your-nvidia-api-key"
.\run_meow.ps1
```

Keep that PowerShell window open. The API listens at `http://127.0.0.1:8000`.
Check that it is responding from another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

The readiness endpoint reports the selected provider and model. A `degraded`
status means the provider API key is missing or not available to the process.
To use OpenAI instead, set the provider and key before starting the API:

```powershell
$env:PROVIDER = "openai"
$env:OPENAI_API_KEY = "your-openai-api-key"
.\run_meow.ps1
```

`MODEL` can override the default model for the selected provider. You can set
these variables in PowerShell as above or in a local `.env` file at the
repository root. `.env` is ignored by Git; do not commit keys.

### Connect VS Code

Open the Meow extension folder, `meow/meow`, in VS Code and run the extension
in an Extension Development Host (use **Run Extension** / `F5` if your VS Code
setup provides that launch action). The extension uses
`http://127.0.0.1:8000` by default. To point it elsewhere, set
`meow.serverUrl` in VS Code settings.

Once the extension is running, open the Meow chat panel in the secondary
sidebar. Use the attach buttons in chat to include selected files or a folder.
The editor context-menu commands include **Meow: Explain this code**,
**Meow: Debug this**, and **Meow: Review this code** when text is selected.

## Run the API directly

If you do not need the PowerShell helper, the equivalent host command from the
repository root is:

```powershell
python -m pip install -r requirements.txt
$env:NVIDIA_API_KEY = "your-nvidia-api-key"
python -m uvicorn main:app --app-dir meow --host 127.0.0.1 --port 8000
```

Run the API on the host when you want to use Meow with VS Code workspaces in
different folders. `run_meow.ps1` starts the API from the repository root and
does not pin it to one workspace. Docker must still be running for isolated
agent commands.

## Run with Docker Compose

Compose mode runs the API in a container and mounts exactly one host workspace
at `/workspace`. Set the path and provider key in the shell or in the ignored
root `.env` file, then start the service:

```powershell
$env:MEOW_WORKSPACE_HOST_PATH = (Get-Location).Path
$env:NVIDIA_API_KEY = "your-nvidia-api-key"
docker compose up --build
```

Use the extension with that mounted workspace. To work in arbitrary local
folders, stop Compose and use host mode instead:

```powershell
docker compose stop
.\run_meow.ps1
```

Compose publishes the API only on `127.0.0.1:8000`. It mounts the Docker socket
so Meow can start command sandboxes; the API container therefore has control of
the host Docker daemon. Do not expose this service to untrusted networks.

## Configuration

| Variable | Purpose | Default |
| --- | --- | --- |
| `PROVIDER` | Model provider: `nvidia` or `openai` | `nvidia` |
| `MODEL` | Model name for the selected provider | Provider-specific |
| `NVIDIA_API_KEY` | Credential for the NVIDIA provider | Not set |
| `OPENAI_API_KEY` | Credential for the OpenAI provider | Not set |
| `MEOW_WORKSPACE_ROOT` | Restrict workspace access to this root; used by Compose | Not set in host mode |
| `MEOW_WORKSPACE_HOST_PATH` | Host workspace mounted by Compose | Required by Compose |
| `MEOW_DATA_DIR` | Directory for persistent SQLite session data | `~/.meow` |
| `MEOW_CONTEXT_TOKENS` | Context size used for conversation management | `32000` |
| `MEOW_SESSION_TOKEN_BUDGET` | Optional per-session estimated token ceiling | Disabled |
| `MEOW_MAX_COMPLETION_TOKENS` | Maximum generated tokens when a session budget is enabled | `8192` |
| `MEOW_INPUT_COST_PER_MILLION` | Optional input-token rate used for cost estimates | Not set |
| `MEOW_OUTPUT_COST_PER_MILLION` | Optional output-token rate used for cost estimates | Not set |
| `MEOW_SANDBOX_MEMORY` | Default memory limit for command sandboxes | `2g` |
| `MEOW_SANDBOX_CPUS` | Default CPU limit for command sandboxes | `2` |
| `MEOW_SANDBOX_PIDS` | Default process limit for command sandboxes | `512` |
| `MEOW_SANDBOX_NETWORK` | Sandbox network policy | `installs` |
| `MEOW_MCP_CONFIG` | Path to an optional MCP server configuration JSON file | MCP disabled |

Token budgets and cost reports are estimates, not strict billing limits.
Provider-reported usage is used when available; otherwise usage is estimated.
Set both cost-rate variables to enable an estimated USD amount.

## Command sandboxing and approvals

Commands run in disposable Docker containers, not in the host terminal.
Supported toolchains include Python, Node.js, Maven, Rust, Go, Ruby, PHP,
.NET, and C/C++. The exact permitted commands and network behavior are
controlled by Meow's toolchain and policy rules.

Containers are removed after each command, while selected dependency
directories may be retained in Docker volumes. Commands that install
dependencies may use the network; other commands are more restricted. Starting
a long-running development server is not supported in these disposable
containers: start the server yourself in the project terminal, then ask Meow
to run tests or smoke checks against it.

Meow asks for approval before running proposed commands and other protected
actions. Pending approvals are stored persistently, expire, and can be used
only once. Review the displayed command or diff before approving it.

## Optional MCP tools

MCP support is off unless `MEOW_MCP_CONFIG` points to a JSON file. The Python
`mcp` package is needed when MCP is enabled. A minimal configuration looks
like this:

```json
{
  "servers": {
    "example": {
      "command": "python",
      "args": ["-m", "your_mcp_server"],
      "tools": ["lookup"],
      "quarantine": true
    }
  }
}
```

Set `MEOW_MCP_CONFIG` to the file path before starting Meow. The `tools`
allow-list limits which tools are exposed. MCP servers run as local programs
by default, so configure only servers you trust. For isolation, a server can
be run in Docker by configuring a `sandbox` image that already exists locally;
Docker-isolated MCP servers do not receive workspace files. External tool
calls require user approval.

## HTTP API

The service also exposes interactive API documentation at
`http://127.0.0.1:8000/docs` while it is running.

| Route | Purpose |
| --- | --- |
| `GET /health/live` | Liveness probe |
| `GET /health/ready` | Readiness, provider, and model |
| `POST /api/chat` | Non-streaming chat |
| `POST /api/stream` | Streaming chat and tool approval events |
| `POST /api/agent` | Run an agent task against a workspace |
| `POST /api/approve` | Approve or deny a pending action |
| `POST /api/plan` | Create a task plan and bounded dependency graph |
| `POST /api/review` | Review supplied code |
| `POST /api/explain` | Return a structured code explanation |
| `/api/sessions...` | Create, list, retrieve, update, and delete sessions; manage checkpoints |
| `GET /api/usage` | Token usage and optional estimated cost |
| `GET /api/telemetry` | Request telemetry counters |

The API has no user authentication. Keep it on loopback and use it only in a
trusted local environment. The extension sends chat and attached file contents
to the configured model provider.

## Development and tests

### Python backend

From the repository root:

```powershell
python -m pip install -r requirements.txt
python -m pip install "pytest>=8.0" "pytest-timeout>=2.3" mcp
python -m pytest -q meow/tests
```

`mcp` is installed for the MCP client tests; it is not required for normal
usage when MCP support is disabled.

### VS Code extension

From `meow/meow`:

```powershell
npm ci
npm test
```

The `npm test` script runs ESLint and the VS Code extension tests.

### CI and evaluation cases

GitHub Actions runs the Python test suite on pushes and pull requests using
Python 3.12. The deterministic agent evaluation cases live in `meow/evals`;
they are separate from the unit-test suite and model-backed results can vary
by provider and model.

## Security and known limitations

- Keep the API bound to loopback. It does not authenticate users.
- Compose mounts the Docker socket; anyone who can control the API container
  may be able to control the Docker daemon.
- Chat, code context, and attached text are sent to the configured model
  provider. Do not submit secrets or sensitive source unless permitted by your
  provider and your organization's policies.
- File filtering and workspace guardrails reduce risk but are not a guarantee
  that every sensitive value or unsafe model suggestion will be detected.
- Command sandboxes are disposable. They are not persistent development
  environments and cannot host long-running servers for the extension.
- Model behavior, latency, context limits, and tool-use reliability depend on
  the selected provider and model.
- Token usage and costs may be estimates.

## Repository layout

```text
.
|-- .github/workflows/       # GitHub Actions CI
|-- meow/                    # Python API and agent implementation
|   |-- evals/               # Model-backed evaluation cases and runner
|   |-- meow/                # VS Code extension
|   `-- tests/               # Python tests
|-- Dockerfile               # API container
|-- docker-compose.yml       # Local API deployment
|-- requirements.txt         # Python runtime dependencies
|-- run_meow.ps1             # Windows host-mode API launcher
|-- setup.py                 # Python package metadata
`-- pyproject.toml            # Python build-system configuration
```
