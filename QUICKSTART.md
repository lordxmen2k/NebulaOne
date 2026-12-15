# NebulaOne Quick Start

Start the server on the Windows GPU box, then connect a client over WebSocket.

> **Client status:** the only client that opens a network connection today is the
> Python reference client (`nebulaone-refclient`). The macOS Swift package
> (`client-macos/`) builds and tests its capture/protocol core, but its network
> transport is Milestone 4 and it cannot connect yet.

## 1. Prerequisites

- [uv](https://docs.astral.sh/uv/) on `PATH`
- **Ollama 0.32.4+** with the L1 model (skip if you only want the offline scripted actor):
  ```powershell
  ollama pull qwen3:4b-instruct-2507-q4_K_M
  ```
- Install the workspace once from the repo root:
  ```powershell
  cd G:\Projects\NebulaOne
  uv sync --all-packages
  ```

## 2. Start Ollama (required for `--actor llm`)

The default Ollama port is `11434`. If the Ollama desktop app is running, you can
skip this step. To run a dedicated server with weights on the data drive:

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_MODELS = 'G:\NebulaOne\models'
ollama serve
```

`serve --actor llm` checks the endpoint and model and warms the model up. If
Ollama is unreachable or the model is missing it exits with code **4** and a
message telling you what to pull; it does not start Ollama for you.

## 3. Start the server

From `G:\Projects\NebulaOne`:

```powershell
# With the local model (default: ws://127.0.0.1:8765)
uv run nebulaone-server serve --actor llm

# With a dedicated Ollama endpoint / different model
uv run nebulaone-server serve --actor llm `
  --ollama-url http://127.0.0.1:11434 `
  --model qwen3:4b-instruct-2507-q4_K_M

# Deterministic offline demo, no model or Ollama needed
uv run nebulaone-server serve --actor scripted
```

Wait for the banner:

```
NebulaOne server listening on ws://127.0.0.1:8765 (protocol v1, actor <model>, runtime ...)
```

Options: `--port 8765` (default), `--port 0` picks a free port and prints it in
the banner, `--host 127.0.0.1` (default; loopback only), `--transport ws`
(default) or `tcp` or `both`, `--max-steps 20`.

**Security note:** there is no TLS, pairing or authentication yet. Keep the
bind host on `127.0.0.1`. Do not bind a LAN or public interface until M4.

## 4. Connect a client

In a second terminal, from the repo root:

```powershell
# Run a scripted task by id
uv run nebulaone-refclient --port 8765 --task notes_hello

# Run a free-form goal (needs --actor llm; the scripted actor only knows task ids/scripted goals)
uv run nebulaone-refclient --port 8765 --goal "Open Notes and type 'Quickstart check'."

# Show the JSON report (actions, statuses, per-step latency)
uv run nebulaone-refclient --port 8765 --task notes_hello --json

# Talk to a TCP server instead (--transport tcp)
uv run nebulaone-refclient --port 8765 --task toggle_dark --transport tcp
```

Task ids: `notes_hello`, `toggle_dark`, `files_select`, `notes_and_dark`,
`dark_mode_roundtrip` (`uv run nebulaone-server tasks` lists them).

Expected human output ends with:

```
LATENCY p50=...ms p95=...ms steps=N
RESULT ok=True steps=N
```

If you started the server with `--port 0`, use the port from its banner. If the
server is on another machine on your trusted network, the client's `--host`
must point at it and the server's bind host must be changed explicitly
(see the security note above).

Exit codes: `0` verified success, `1` protocol/server/connection/timeout error
(`unknown_goal`, `actor_error`, `model_error`, `connection_failed`, ...), `2`
unknown task id.

## 5. Stop

Press `Ctrl+C` in the server terminal. To unload the model from VRAM afterwards:

```powershell
ollama stop qwen3:4b-instruct-2507-q4_K_M
```

## Troubleshooting

- **Exit code 4 on `serve`:** Ollama is not reachable at `--ollama-url` or the
  model is not pulled. Check `ollama list`, `ollama pull qwen3:4b-instruct-2507-q4_K_M`,
  or pass the correct `--ollama-url` (or `NEBULAONE_OLLAMA_URL`).
- **Port 8765 already in use:** the server fails to bind. Pick another port or
  use `--port 0` and read the banner for the bound port.
- **`connection_failed`:** the server is not running, or client and server
  transports do not match (`ws` vs `tcp`).
- **`unknown_goal`:** the `--task` id does not exist, or a free-form `--goal`
  (one that is not exactly a scripted task's goal text) was sent to
  `--actor scripted`. Use `--actor llm` for free-form goals.

## Optional checks before starting

```powershell
uv run nebulaone-server preflight   # free VRAM and model tier fit
uv run nebulaone-server tasks       # list scripted task ids
uv run python -m unittest discover -s server/tests
uv run python -m unittest discover -s client-reference/tests
```

Full reference: [`README.md`](README.md).
