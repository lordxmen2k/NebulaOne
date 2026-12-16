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
   Wait for `NebulaOne server listening on ws://0.0.0.0:8765 ...`. The banner
   and `Get-NetTCPConnection -State Listen -LocalPort 8765` must show
   `0.0.0.0:8765` (or a specific LAN IP), not `127.0.0.1:8765` — a loopback
   listener is unreachable from another machine. If you use `--port 0`, read
   the actual port from the banner.
2. Allow inbound TCP port `8765` on the server's firewall (admin PowerShell,
   Private network profile; the active network must be Private, not Public):
   ```powershell
   New-NetFirewallRule -DisplayName "NebulaOne WS 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -Profile Private -Action Allow
   ```
   With `--transport both --port 8765`, the WebSocket listener is on `8766`
   (`--port + 1`); open that port too. Without a rule the firewall drops
   packets silently, which the client reports as a WebSocket handshake timeout.
3. Find the server's LAN IPv4 address (e.g. `192.168.68.68` on the dev box):
   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | Select-Object InterfaceAlias,IPAddress
   ```
   Use the physical LAN adapter, not WSL/Hyper-V or VPN adapters (e.g. NordLynx).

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

Check TCP reachability from the client machine before debugging the client:

```powershell
Test-NetConnection 192.168.68.68 -Port 8765
# TcpTestSucceeded : True   -> bind and firewall are fine; check --host/--port/--transport
# TcpTestSucceeded : False  -> server bound to 127.0.0.1, firewall drops 8765, or network/VPN routing issue
```

**Security note:** there is no TLS, pairing, or authentication yet. Anyone who
can reach the exposed port on your LAN can submit goals to the server. Keep the
exposure to a trusted network until M4 adds TLS/pairing. Note also that the
actor currently drives the server-side virtual desktop, not the client's screen
(M3/M4 bring the macOS capture/executor).

## Execute actions on this Mac (`--execute`, macOS only)

By default the client only prints the action lines it receives. On macOS you can
apply each line to the local screen as it arrives by passing `--execute`:

```bash
uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --task notes_hello --execute
```

- Uses CoreGraphics through Python `ctypes` (stdlib only; no PyObjC, no new
  dependencies). It moves/clicks/double-clicks the pointer, scrolls, types
  Unicode text, presses key combos (`key ctrl+s`, `key enter`, ...), and waits
  (`wait <ms>`). `done` is a no-op.
- **Requires Accessibility permission** for the terminal app: System Settings →
  Privacy & Security → Accessibility (enable Terminal/iTerm/your shell host).
  The first run triggers the system prompt; until granted, the client exits with
  code 3 and an `--execute unavailable: ...` message. Some setups also need
  Input Monitoring enabled.
- If the permission is missing or the client is not on macOS it exits 3 and
  injects nothing.
- Every applied action prints `EXEC <seq>: <line>`; failures print
  `EXEC-ERROR <seq>: ...` and make the exit code 1 while the stream keeps
  running.
- **Verify typing in isolation (no server, no clicks):** run this, then click
  into a text field (e.g. TextEdit) within 3 seconds — the client posts the
  text to whatever has focus:
  ```bash
  uv run python -c 'import time; from nebulaone_refclient.executor import ActionExecutor, make_driver; e = ActionExecutor(make_driver()); print("click a text field within 3s", flush=True); time.sleep(3); e.execute_line("type \"hello from NebulaOne\"")'
  ```
  Pointer-only check: `uv run python -c 'from nebulaone_refclient.executor import ActionExecutor, make_driver; ActionExecutor(make_driver()).execute_line("move 500 500")'`.
- **Important caveat:** the server's actor still observes its virtual desktop,
  so the coordinates/text it emits describe the simulation, not your Mac's real
  screen. On a real Mac the same click can hit desktop widgets, Dock icons, or
  a window's minimize/close buttons; a click on empty wallpaper can trigger
  macOS "Click wallpaper to reveal desktop" (windows slide aside, Calendar and
  other widgets show up), where typed text has no field to land in. Expect
  arbitrary effects and different results run to run. The client prints a
  `WARNING: --execute ...` line on stderr when this mode starts. `--execute` is
  a development/demo switch for exercising the input path; real screen
  understanding (Mac frames → server, Swift executor) lands in M3/M4.

## Real-screen loop (`--observe`, macOS only)

Without `--observe` the server plans against its own virtual desktop. With
`--observe` the client sends a live accessibility observation of this Mac in a
`frame` message (`observation: {state, a11y}`) before the goal and again after
each executed action; the server actor plans from that observation and waits
for the next frame (`--observation-timeout` on `serve`, default 10 s) before the
following step.

The observer only reads the **frontmost app**. Started from a terminal, that is
the terminal — so the model receives the terminal window's elements, and a goal
like "click Save" has no matching element. To drive another app, start the
client after a short delay and switch to the target app in the meantime:

```bash
(sleep 4; uv run nebulaone-refclient --host 192.168.68.68 --port 8765 \
  --goal 'Type "Hello, Nebula" into the focused document.' --observe --execute) &
# within 4 seconds click the target app (e.g. a TextEdit document)
```

Or name the application in the goal: "Open Notes, type a poem and save.",
"use Notes to write a note to Elena that I will be late on Tuesday", "open
TextEdit and type a poem". The server emits `open "Notes"` / `open "TextEdit"`
first; with `--execute` the client runs `open -a "<name>"` and waits until that
app is frontmost before sending the next observation. Recognised names include
Notes, TextEdit, System Settings/Settings, Finder/Files, Safari, Chrome, Mail,
Calendar, Reminders, Messages, Terminal, Calculator, Preview, Pages, Numbers,
Keynote, Music, Photos, Maps, FaceTime, App Store, and Microsoft Word/Excel/
PowerPoint. For any other app, ask for it explicitly (the model can emit
`open "<name>"` for apps it recognises).

Print the raw observation the server would receive (useful to see which
elements and names exist before writing a goal):

```bash
uv run python -c "import json; from nebulaone_refclient.observer import make_observer; print(json.dumps(make_observer().observe(), indent=2))"
```

- **Permissions:** grant your terminal app **Automation → System Events**
  (so `osascript` can query the UI) and **Accessibility** (for `--execute`): both
  under System Settings → Privacy & Security. `--observe` alone only reads the
  screen; `--execute` applies the actions. Without permission the client exits
  `3` with an `--observe unavailable` / `--execute unavailable` message.
- **What is observed:** frontmost app name, focused element role (`text_focus`
  is true when the focused element is a text field/area, including macOS's
  "text entry area" role), the focused text field/area content (`focused_text`,
  up to 240 characters, so the model can confirm its typing took effect), all
  windows of the frontmost app, and the direct UI elements of the front window
  (buttons, text areas, fields, checkboxes, popups, ...), each with a
  click-ready normalized center coordinate. Secure text fields are not read.
  No pixels/screenshots are read.
- **Repeat guard:** if the model emits the same action line again while the
  observation is unchanged from the previous step, the server ends the goal
  without re-executing it (`usage.stopped = "repeated_action"`), so a model
  loop cannot type or click the same control twice.
- **What the server returns:** actions planned against that observation
  (`task: null, verified: null` in `status.usage`). An `open "<app>"` line runs
  `open -a <app>` (launches or activates the app) and the client waits up to
  8 s for that app to be frontmost before observing again. A `type` line may
  contain `\n` escapes (for example a poem or a multi-paragraph note); with
  `--execute` the client types each line and presses Enter between them. The
  client reports success (`RESULT ok=True`) when the stream ends idle without
  errors.
- **Caveats:** the observer is one accessibility level deep under the front
  window and is a snapshot; the AppleScript bridge has not been verified on Mac
  hardware in this repo's test setup (its output parser and the loop are unit
  tested, and a synthetic observation was verified against the real model). There
  is no confirmation/safety gate yet — keep goals short and watch the screen.
  `stop`/Ctrl+C cancels the goal on the server.

## Options

| Option | Default | Meaning |
|---|---|---|
| `--host` | `127.0.0.1` | server hostname or IP (use the server's LAN IP for a remote server) |
| `--port` | `8765` | server port (the WebSocket port if server used `--transport both`) |
| `--transport` | `ws` | `ws` (WebSocket) or `tcp` (NDJSON); must match the server's transport |
| `--task <id>` | — | run a scripted task: `notes_hello`, `toggle_dark`, `files_select`, `notes_and_dark`, `dark_mode_roundtrip` |
| `--goal <text>` | — | free-form goal (needs `--actor llm` on the server) |
| `--json` | off | print the JSON report (`transport`, `actions`, `statuses`, `executed`, `step_ms`, `latency`) |
| `--timeout` | `10` | connection and response timeout in seconds |
| `--execute` | off | apply received actions to this Mac's screen (macOS CoreGraphics; needs Accessibility permission; exit 3 if unavailable) |
| `--observe` | off | send real-screen observations from macOS System Events in `frame.observation` so the server plans against the live screen (needs Automation/Accessibility permission; exit 3 if unavailable) |

## Output and exit codes

Human output lists `ACTION ...` lines, `STATUS ...` lines, then:

```
LATENCY p50=...ms p95=...ms steps=N
RESULT ok=True steps=N
```

Exit codes: `0` verified success (or remote-screen idle success), `1`
protocol/server/connection/timeout error or an action execution / observer error
(`unknown_goal`, `actor_error`, `model_error`, `observation_timeout`,
`observer_error`, `connection_failed`, ...), `2` unknown task id, `3`
`--execute` or `--observe` unavailable (non-macOS or permission not granted).

## Troubleshooting

- **`WebSocket handshake timed out`**: the connect attempt reached the network
  but no WebSocket upgrade response came back. Most common causes, in order:
  the server is still bound to `127.0.0.1` (restart with `--host 0.0.0.0` and
  check `Get-NetTCPConnection -State Listen -LocalPort 8765` shows `0.0.0.0`);
  Windows Firewall is dropping TCP 8765 (add the inbound rule on the Private
  profile); the client is using the wrong IP (use the physical LAN adapter, not
  a WSL/Hyper-V/VPN address); or the transport differs (`ws` vs `tcp`). Run
  `Test-NetConnection <server-lan-ip> -Port 8765` from the client: `True` means
  the path works and the address/port/transport is wrong, `False` means bind,
  firewall, or routing.
- **`connection_failed`** (same machine or remote): the server is not running,
  is bound to `127.0.0.1` only, the firewall is blocking the port, or
  `--host`/`--port`/`--transport` doesn't match the server. Check the server
  banner and re-run with `--host` set to the server's LAN IP. A local client on
  `127.0.0.1` can succeed even when the remote path is blocked, so test from
  the remote machine.
- **`unknown_goal`**: the `--task` id doesn't exist, or a free-form `--goal`
  was sent to a server running `--actor scripted`.
- **`--execute unavailable: ... Accessibility permission ...`**: grant
  Accessibility to the terminal app in System Settings → Privacy & Security →
  Accessibility (and Input Monitoring), restart the terminal, and retry. On
  Windows/Linux `--execute` is not implemented and exits 3 without touching
  the screen.
- **`--observe unavailable: ...`**: `--observe` is macOS-only; on macOS grant
  Automation → System Events (and Accessibility) to your terminal in System
  Settings → Privacy & Security, restart the terminal, and retry.
- **`observation_timeout`**: the server asked for the next observation frame
  and the client did not send one within `--observation-timeout` on `serve`
  (default 10 s). The observer may be blocked on a permission prompt or the
  client was interrupted.
- **Timeout after connecting**: the server is warming the model up; the first
  request on a cold model can take longer than a warm one.

Tests live in `tests/test_refclient.py` and run against local loopback sockets;
they need no live server:

```powershell
uv run python -m unittest discover -s client-reference/tests
```
