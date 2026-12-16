# NebulaOne Quick Start

Start the server on the Windows GPU box, then connect a client over WebSocket —
either on the same machine or from another machine on your network.

> **Client status:** the only client that opens a network connection today is the
> Python reference client (`nebulaone-refclient`). The macOS Swift package
> (`client-macos/`) builds and tests its capture/protocol core, but its network
> transport is Milestone 4 and it cannot connect yet.

## 1. Prerequisites (server machine)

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
# With the local model (default: ws://127.0.0.1:8765, same machine only)
uv run nebulaone-server serve --actor llm

# With a dedicated Ollama endpoint / different model
uv run nebulaone-server serve --actor llm `
  --ollama-url http://127.0.0.1:11434 `
  --model qwen3:4b-instruct-2507-q4_K_M

# Expose to another machine on your LAN (see Step 4b)
uv run nebulaone-server serve --actor llm --host 0.0.0.0 --port 8765

# Deterministic offline demo, no model or Ollama needed
uv run nebulaone-server serve --actor scripted
```

Wait for the banner:

```
NebulaOne server listening on ws://127.0.0.1:8765 (protocol v1, actor <model>, runtime ...)
```

Options: `--port 8765` (default), `--port 0` picks a free port and prints it in
the banner, `--host 127.0.0.1` (default; loopback only), `--transport ws`
(default) or `tcp` or `both`, `--max-steps 20`, `--quiet`.

The server also prints timestamped activity to stderr while it runs, so you can
watch what it is doing — client connections, the received goal, each step's
observed state and chosen action with infer time, the result, and errors:

```
[15:38:14] client connected from ('192.168.68.50', 61002) session=ce12d54c9256 (ws)
[15:38:14] hello session=ce12d54c9256 client='refclient' platform='windows-ref' displays=1
[15:38:14] text session=ce12d54c9256 goal='Open Settings and turn on dark mode.'
[15:38:14] goal start session=ce12d54c9256 task=toggle_dark max_steps=20
[15:38:14] step 1 observe session=ce12d54c9256 state={"open_windows":[],...}
[15:38:14] step 1 action session=ce12d54c9256: click 57 211 (infer 3.2 ms)
[15:38:14] goal done session=ce12d54c9256 task=toggle_dark steps=2 verified=True
[15:38:14] client disconnected session=ce12d54c9256 (ws)
```

**Security note:** there is no TLS, pairing or authentication yet. The default
bind host is `127.0.0.1` (same machine only). If you bind `0.0.0.0` so another
machine can connect (Step 4b), do it only on a trusted LAN — anyone who can
reach the port can submit goals to the server. Keep the port closed to the
internet until M4 adds TLS/pairing.

## 4. Connect a client

The client machine (same or remote) needs only this repo and uv — not Ollama,
not the model, and not `nebulaone-server`. The model stays on the server.

### 4a. Client on the same machine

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

If you started the server with `--port 0`, use the port from its banner.

### 4b. Client on another machine (remote server)

The server binds `127.0.0.1` by default, so a remote client cannot reach it
until you expose it explicitly.

**On the server machine:**

1. Start the server bound to a reachable interface and note the banner:
   ```powershell
   uv run nebulaone-server serve --actor llm --host 0.0.0.0 --port 8765
   # banner: NebulaOne server listening on ws://0.0.0.0:8765 ...
   ```
   The banner must show `0.0.0.0` (or a specific LAN IP), not `127.0.0.1`. A
   `127.0.0.1` listener is reachable only from the server machine itself; a
   remote client's handshake will wait and time out.
   ```powershell
   # confirm the listener address (expect 0.0.0.0:8765, not 127.0.0.1:8765)
   Get-NetTCPConnection -State Listen -LocalPort 8765 | Select-Object LocalAddress,LocalPort,OwningProcess
   ```
2. Open the port in the firewall (admin PowerShell, Private network profile).
   Make sure Windows treats the active network as Private, not Public:
   ```powershell
   New-NetFirewallRule -DisplayName "NebulaOne WS 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -Profile Private -Action Allow
   ```
   `--transport both --port 8765` puts WebSocket on `8766`; open that port too.
   Without this rule the firewall drops packets silently, which the client
   also sees as a WebSocket handshake timeout.
3. Find the server's LAN IPv4 address (use the physical LAN adapter, not
   WSL/Hyper-V or VPN adapters such as NordLynx):
   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | Select-Object InterfaceAlias,IPAddress
   ```

**On the client machine:**

```powershell
git clone https://github.com/lordxmen2k/NebulaOne.git
cd NebulaOne
uv sync --all-packages

# --host = the server's LAN IP from the step above
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --task notes_hello

# Free-form goal against the server's LLM actor
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --goal "Open Notes and type 'Hi'."
```

Add `--transport tcp` only if the server runs `--transport tcp` (both default to
WebSocket). If the server used `--port 0`, read the actual port from its banner.

Before blaming the client, check plain TCP reachability from the client machine:

```powershell
Test-NetConnection <server-lan-ip> -Port 8765
# TcpTestSucceeded : True   -> bind and firewall are right; check host/port/transport
# TcpTestSucceeded : False  -> server is bound to 127.0.0.1, firewall blocks it, or network/VPN routing
```

If the client reports a **WebSocket handshake timeout**, the server is almost
always still bound to `127.0.0.1` or the firewall is dropping the port (step 1
and 2 above); a wrong IP or differing transport can look the same. A client on
the same machine connecting over `127.0.0.1` works even with these wrong, so
test the remote path from the actual remote machine.

**Security note:** there is no TLS, pairing or authentication yet; anyone who
can reach the exposed port can submit goals to the server. Keep it to a trusted
LAN until M4 adds TLS/pairing. The actor also operates the server's virtual
desktop today, not the remote client's screen (M3/M4 bring macOS capture and
execution).

### Expected output

Human output ends with:

```
LATENCY p50=...ms p95=...ms steps=N
RESULT ok=True steps=N
```

Task ids: `notes_hello`, `toggle_dark`, `files_select`, `notes_and_dark`,
`dark_mode_roundtrip` (`uv run nebulaone-server tasks` lists them).

Exit codes: `0` verified success (or remote-screen idle success), `1`
protocol/server/connection/timeout error or an action execution / observer error
(`unknown_goal`, `actor_error`, `model_error`, `observation_timeout`,
`observer_error`, `connection_failed`, ...), `2` unknown task id, `3`
`--execute` or `--observe` unavailable (non-macOS or missing permission).

### Apply the actions to this Mac's screen (`--execute`, macOS only)

By default the client prints the action lines without touching the screen. On
macOS, add `--execute` to post them as real mouse/keyboard events:

```bash
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --task notes_hello --execute
```

- Grant **Accessibility** permission to your terminal app first: System
  Settings → Privacy & Security → Accessibility (and Input Monitoring if asked),
  then restart the terminal. Without it the client exits `3` and injects
  nothing.
- Each applied line prints `EXEC <seq>: <line>`; failures print `EXEC-ERROR`.
- **Caveat:** the server actor still observes its virtual desktop, so the
  coordinates and text it emits are from the simulation, not your Mac's real
  apps. Expect arbitrary real-screen effects — clicks can hit desktop widgets,
  launch apps, or minimize/close the terminal window, and results differ run to
  run as your screen changes. A `WARNING: --execute ...` line is printed on
  stderr when the mode starts. `--execute` lets you see the real input path
  work; true screen understanding and the Swift client executor land in M3/M4.

### Real-screen loop (`--observe --execute`, macOS only)

The `--execute` mode above replays the server's *virtual-desktop* coordinates.
For a loop over the **real** Mac screen, add `--observe`: the client reads the
frontmost app's windows and UI elements through System Events and sends them as
`frame.observation`; the server actor plans from that observation and waits for
a fresh frame after every action.

The observer reads the **frontmost app** only. When you start the client from a
terminal, the terminal itself is frontmost, so the model sees the terminal
window (no "Save button" exists there unless an app with one is in front). To
drive another app, let the client start after you switch to it:

```bash
(sleep 4; uv run nebulaone-refclient --host 192.168.68.68 --port 8765 \
  --goal 'Type "Hello, Nebula" into the focused document.' --observe --execute) &
# within 4 seconds click the target app (e.g. a TextEdit document)
```

Or name the application in the goal itself: "Open Notes, type a poem and save.",
"use Notes to write a note to Elena that I will be late on Tuesday", "open
TextEdit and type a poem". In remote-screen mode the server then emits
`open "Notes"` / `open "TextEdit"` first, and with `--execute` the client runs
`open -a "<name>"` and waits until that app is frontmost before sending the
observation; no delayed start is needed. Recognised names include Notes,
TextEdit, System Settings/Settings, Finder/Files, Safari, Chrome, Mail,
Calendar, Reminders, Messages, Terminal, Calculator, Preview, Pages, Numbers,
Keynote, Music, Photos, Maps, FaceTime, App Store, and Microsoft Word/Excel/
PowerPoint.

To see exactly what the server receives, print the observation:

```bash
uv run python -c "import json; from nebulaone_refclient.observer import make_observer; print(json.dumps(make_observer().observe(), indent=2))"
```

- Write the goal around elements that observation actually lists (role + name,
  one accessibility level under the front window); a goal naming a control that
  is absent gives the model nothing to match.
- Goals can ask the model to compose text instead of quoting it, e.g.
  `--goal "Type a poem into the focused document."` or
  `--goal "Type a note for my accountant Elena that I will be late for the meeting on Tuesday"`.
  The model writes it in one `type` line with `\n` escapes; the client turns
  each `\n` into an Enter key press. Quote the exact text when you want it
  copied verbatim.
- Grant your terminal **Automation → System Events** (for `--observe`) and
  **Accessibility** (for `--execute`): System Settings → Privacy & Security →
  Automation / Accessibility, then restart the terminal. Missing permission
  exits `3` (`--observe unavailable` / `--execute unavailable`).
- `--observe` without `--execute` only reports what the server would do
  (actions printed, screen untouched).
- Observation scope: frontmost app, windows, focused role (`text_focus`), the
  focused text field's content (`focused_text`, up to 240 characters, so the
  model can see that typing worked), and direct UI elements of the front window
  with click-ready coordinates — a snapshot, not pixels. The AppleScript
  observer has not been verified on Mac hardware yet in this repo's test setup;
  the parser and loop are tested and a synthetic observation was verified with
  the real model.
- Repeat guard: if the model asks for the same action again while the
  observation did not change, the server does not execute it a second time and
  ends the goal (`usage.stopped = "repeated_action"` in the status line, log
  `stopped=repeated_action`). This prevents duplicate typing or clicks when an
  app exposes no visible change.
- Server option `--observation-timeout` (default 10 s) bounds how long it waits
  for the client's next observation frame; exceeding it returns
  `error observation_timeout`. Usage is reported as
  `{task: null, verified: null}` for remote-screen goals.
- No confirmation/safety gate exists yet — keep goals small and watch the
  screen.

Full client options: [`client-reference/README.md`](client-reference/README.md).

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
- **Client says `WebSocket handshake timed out` (or `connection_failed`) from
  another machine:** the server is still bound to `127.0.0.1` — restart it with
  `--host 0.0.0.0` and confirm `Get-NetTCPConnection -State Listen -LocalPort 8765`
  shows `0.0.0.0:8765`; or Windows Firewall is dropping TCP 8765 — add the
  inbound rule from Step 4b on the Private profile; or the client is using the
  wrong IP (use the physical LAN adapter, not WSL/Hyper-V/VPN) or a different
  transport (`ws` vs `tcp`). Verify from the client with
  `Test-NetConnection <server-lan-ip> -Port 8765`: `TcpTestSucceeded : True`
  means the network path is fine and the problem is the address/port/transport;
  `False` means bind, firewall, or routing.
- **`connection_failed` on the same machine:** the server is not running, or
  client and server transports do not match (`ws` vs `tcp`). A local client on
  `127.0.0.1` can work even when the remote path is blocked, so always test
  from the remote machine.
- **`unknown_goal`:** the `--task` id does not exist, or a free-form `--goal`
  (one that is not exactly a scripted task's goal text) was sent to
  `--actor scripted`. Use `--actor llm` for free-form goals.
- **`--execute` hits the wrong things (random apps open, terminal minimizes,
  typing goes nowhere, windows slide to the side):** expected. The server actor
  emits coordinates for its virtual desktop, so on your Mac they land on
  whatever is at that spot, and the result changes as your screen changes.
  Clicking the wallpaper on current macOS triggers "Click wallpaper to reveal
  desktop" (windows slide aside, desktop widgets such as Calendar appear), and
  typing only goes to a focused text field — the desktop/widgets have none.
  The client's type path itself works when a field is focused (see docs for the
  3-second focused typing test). Stop it (`Ctrl+C`) and do not use `--execute`
  for these tasks until real screen understanding lands (M3/M4).
  To check the input backend alone without a server, move the pointer only:
  ```bash
  uv run python -c 'from nebulaone_refclient.executor import ActionExecutor, make_driver; ActionExecutor(make_driver()).execute_line("move 500 500")'
  ```
  Focused typing check (click a text field within 3 seconds):
  ```bash
  uv run python -c 'import time; from nebulaone_refclient.executor import ActionExecutor, make_driver; e = ActionExecutor(make_driver()); print("click a text field within 3s", flush=True); time.sleep(3); e.execute_line("type \"hello from NebulaOne\"")'
  ```
  Because `--execute` injects real clicks/keystrokes, only run it when you can
  tolerate arbitrary input on the current desktop.

## Optional checks before starting

```powershell
uv run nebulaone-server preflight   # free VRAM and model tier fit
uv run nebulaone-server tasks       # list scripted task ids
uv run python -m unittest discover -s server/tests
uv run python -m unittest discover -s client-reference/tests
```

Full reference: [`README.md`](README.md).
