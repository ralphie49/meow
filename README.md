# Meow

Meow is a VS Code-oriented AI coding agent with workspace guardrails, command
sandboxing, approval gates, Git tools, MCP support, and local test evaluation.

## Requirements

- Python 3.10 or newer
- Docker Desktop for command and MCP sandboxing
- An NVIDIA or OpenAI-compatible API key

## Local API

```powershell
python -m pip install -r requirements.txt
$env:NVIDIA_API_KEY="..."
python -m uvicorn main:app --app-dir meow --host 127.0.0.1 --port 8000
```

For the VS Code extension to work with workspaces anywhere on your computer,
run the API on the host instead of in Compose. This lets the API access the
workspace path VS Code sends, while Docker remains available for isolated
command sandboxes:

```powershell
Set-Location C:\path\to\meow
docker compose stop
.\run_meow.ps1
```

Keep that PowerShell window open while using the extension. The script uses the
repository's `venv` and `.env`, binds only to `127.0.0.1:8000`, and clears any
fixed Docker workspace mapping from the current shell. Docker Desktop must stay
running for sandboxed commands.

## Container

The container exposes the API only on loopback:

```powershell
docker compose up --build
```

Configure provider credentials in `.env`. The API has liveness and readiness
endpoints at `/health/live` and `/health/ready`.

Compose mode mounts exactly one host workspace. It is suitable when the API
should be containerized and you will work only inside that mounted folder:

```powershell
$env:MEOW_WORKSPACE_HOST_PATH = (Get-Location).Path
docker compose up --build
```

On Linux or macOS, set `MEOW_WORKSPACE_HOST_PATH` to the absolute workspace
path on the Docker host before running Compose.

Compose mounts the Docker socket so Meow can start isolated command containers.
That gives the API container control over the Docker daemon; keep the API
loopback-only and do not expose it to untrusted clients.
The default supplementary group is `0`, which matches Docker Desktop on
Windows. On Linux, set `DOCKER_SOCKET_GID` to the numeric group ID of
`/var/run/docker.sock` if it differs.

## Planning, explanations, and usage

- `POST /api/plan` returns a plan plus a bounded, best-effort static graph of
  local imports and module dependencies. Unresolved imports are reported rather
  than guessed.
- `POST /api/explain` returns validated JSON fields for `summary`, `flow`,
  `symbols`, and `caveats`. The endpoint returns `502` if the model response
  does not match that schema.
- `GET /api/usage?session_id=<id>` reports persisted token usage and an
  estimated cost when provider rates are configured.

Set `MEOW_SESSION_TOKEN_BUDGET` to a non-negative integer to enforce an
estimated per-session token ceiling for agent model calls. Each request reserves
an estimated prompt allowance and caps generated tokens to the remaining
budget; a second concurrent model call for the same session is rejected until
the current reservation is released. The
prompt estimate and provider-reported/estimated usage mean this is not a
strict dollar ceiling. `MEOW_MAX_COMPLETION_TOKENS` (default `8192`) limits
each generated response when the session budget is enabled. With no session
budget configured, existing generation behavior is unchanged.

## Chat attachments

In the Meow chat view, use the plus button to attach one or more files, or the
folder button to attach files from a selected folder. Attached text files appear
as removable chips and their contents are included with the next prompt. Folder
scanning is bounded to 1000 directories and up to 20 files; attachments are
limited to 512 KB total and 200 KB per file. Credential/key files, binary or invalid UTF-8 files, files containing
recognized secrets, and folder symlinks escaping the selected folder are
rejected. Files are read and sent to the configured model provider, so review
the selected context before sending it.

Pending approval actions are stored in the same SQLite database with a bounded
expiry and one-time consumption. Use a single shared data directory for
multiple workers on the same host; this local API does not provide user
authentication, so keep it loopback-only and trusted.

Commands launched through Meow run in disposable Docker sandboxes. Long-running
development servers are therefore rejected: their containers stop after the
command and do not publish ports. Start a server yourself in the project
terminal, then ask Meow to run the project's tests or smoke checks. Meow
detects common Node, Python, Flask, ASP.NET, and Go server launch commands and
explains this instead of spending several minutes waiting for a sandbox timeout.

## Tests

```powershell
pytest -q meow/tests
```
