# nebulaone-refclient

Test-only Python reference client for the NebulaOne protocol (v1). It speaks
the real wire protocol over **WebSocket by default** (or `--transport tcp`), so
server work is testable without a Mac or a real screen. It can connect to a
server on the same machine or to a NebulaOne server running on another machine
on your network.

## Requirements

- [uv](https://docs.astral.sh/uv/) on `PATH`
- No model, Ollama, or server package is needed on the client machine — the
  server owns the actor and the model. The client only opens a protocol
  connection to the server.

## Install

From a clone of the repo (workspace root):

```powershell
git clone https://github.com/lordxmen2k/NebulaOne.git
cd NebulaOne
uv sync --all-packages
```

## Connect to a local server

Start the server first (see `../QUICKSTART.md`); default endpoint is
`ws://127.0.0.1:8765`.

```powershell
uv run nebulaone-refclient --task notes_hello
uv run nebulaone-refclient --goal "Open Notes and type 'Quickstart check'."
uv run nebulaone-refclient --task notes_hello --json
uv run nebulaone-refclient --task toggle_dark --transport tcp
```

## Connect to a remote server

The server binds loopback (`127.0.0.1`) by default, so another machine cannot
reach it until the server side is explicitly exposed on the network.

### On the server machine

1. Bind a reachable interface (use your server's LAN IP or `0.0.0.0`) and note
   the port:
   ```powershell
   uv run nebulaone-server serve --actor llm --host 0.0.0.0 --port 8765
   ```
   Wait for `NebulaOne server listening on ws://0.0.0.0:8765 ...`. If you use
   `--port 0`, read the actual port from that banner.
2. Allow inbound TCP port `8765` on the server's firewall (admin PowerShell,
   Private network profile):
   ```powershell
   New-NetFirewallRule -DisplayName "NebulaOne WS 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -Profile Private -Action Allow
   ```
   With `--transport both --port 8765`, the WebSocket listener is on `8766`
   (`--port + 1`); open that port too.
3. Find the server's LAN IPv4 address (e.g. `192.168.68.68` on the dev box):
   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | Select-Object InterfaceAlias,IPAddress
   ```
   Use the physical LAN adapter, not WSL/Hyper-V or VPN adapters.

Ollama stays on the server machine; the client never talks to Ollama directly.

### On the client machine

From the clone, point `--host` at the server's LAN IP:

```powershell
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --task notes_hello
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --goal "Open Notes and type 'Hi'."
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --task notes_hello --json
```

Use `--transport tcp` if the server was started with `--transport tcp`; the
default for both the CLI and the server is WebSocket. If the server machine has
a firewall rule scoped to your IP, that's enough — no other client config is
needed.

**Security note:** there is no TLS, pairing, or authentication yet. Anyone who
can reach the exposed port on your LAN can submit goals to the server. Keep the
exposure to a trusted network until M4 adds TLS/pairing. Note also that the
actor currently drives the server-side virtual desktop, not the client's screen
(M3/M4 bring the macOS capture/executor).

## Options

| Option | Default | Meaning |
|---|---|---|
| `--host` | `127.0.0.1` | server hostname or IP (use the server's LAN IP for a remote server) |
| `--port` | `8765` | server port (the WebSocket port if server used `--transport both`) |
| `--transport` | `ws` | `ws` (WebSocket) or `tcp` (NDJSON); must match the server's transport |
| `--task <id>` | — | run a scripted task: `notes_hello`, `toggle_dark`, `files_select`, `notes_and_dark`, `dark_mode_roundtrip` |
| `--goal <text>` | — | free-form goal (needs `--actor llm` on the server) |
| `--json` | off | print the JSON report (`transport`, `actions`, `statuses`, `step_ms`, `latency`) |
| `--timeout` | `10` | connection and response timeout in seconds |

## Output and exit codes

Human output lists `ACTION ...` lines, `STATUS ...` lines, then:

```
LATENCY p50=...ms p95=...ms steps=N
RESULT ok=True steps=N
```

Exit codes: `0` verified success, `1` protocol/server/connection/timeout error
(`unknown_goal`, `actor_error`, `model_error`, `connection_failed`, ...),
`2` unknown task id.

## Troubleshooting

- **`connection_failed`**: the server is not running, is bound to `127.0.0.1`
  only, the firewall is blocking the port, or `--host`/`--port`/`--transport`
  doesn't match the server. Check the server banner and re-run with `--host`
  set to the server's LAN IP.
- **`unknown_goal`**: the `--task` id doesn't exist, or a free-form `--goal`
  was sent to a server running `--actor scripted`.
- **Timeout after connecting**: the server is warming the model up; the first
  request on a cold model can take longer than a warm one.

Tests live in `tests/test_refclient.py` and run against local loopback sockets;
they need no live server:

```powershell
uv run python -m unittest discover -s client-reference/tests
```
