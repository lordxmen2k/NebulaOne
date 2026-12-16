# NebulaOne

An open-weight, local-first alternative to OpenAI Skydive: talk or type to your computer, it watches the screen as a live stream, and it operates mouse and keyboard across apps in real time.

NebulaOne is split into a **server** and a **client**:

- **Server (Windows GPU box)** — owns every model, routing, safety policy, session memory and audit.
- **Client (macOS 26+, Apple Silicon, Swift)** — owns screen capture, audio I/O, input injection, overlay and the local trust anchor (kill switch, preemption, action-rate cap).

**Status: Milestones 0, 1 and 2 complete.** M2 adds the server **L1 actor loop** (text-in) on a real model: the actor observes the virtual desktop, asks a local Ollama model for the next DSL action, streams the validated line back and reapplies the loop until `done`. It ships with a stdlib **WebSocket (RFC 6455)** server, a reference client that reports per-step latency, and a five-task virtual-desktop bench. Measured on the dev RTX 4070 SUPER with `qwen3:4b-instruct-2507-q4_K_M`: **5/5 scripted tasks verified, 21 steps, per-step latency p50 209–213 ms / p95 244–248 ms** (bench and WebSocket reference client). An opt-in real-screen loop in the reference client (`--observe --execute`, macOS) closes the loop on the actual screen: the client sends accessibility observations from System Events in `frame.observation`, the actor plans from them instead of the virtual desktop, and the session waits for a fresh observation after every action before planning the next one. Verified with a synthetic Mac-style observation and the real model (`Save` button → `click 530 95` → `done`, `ok=True`); the AppleScript observer and CoreGraphics executor are unit-tested at the parsing/mapping layer but have not yet been run on Mac hardware. Without `--observe`, `--execute` still replays virtual-desktop coordinates. The macOS client's Swift core is verified under Swift 6.1 on Linux (41 XCTests); its ScreenCaptureKit layer still needs a run on a Mac. Milestones M0–M7 and the hardware budget are in [`NEBULAONE_PLAN.md`](NEBULAONE_PLAN.md).

## Requirements

- [uv](https://docs.astral.sh/uv/) — the repo pins Python 3.13 in `.python-version` (3.12/3.13 are supported; 3.14 is excluded on purpose)
- `nvidia-smi` on `PATH` — only for `preflight`
- **Ollama 0.32.4+** with an L1 model (default `qwen3:4b-instruct-2507-q4_K_M`, 2.5 GB) — required for `--actor llm` (`serve` default, `bench --actor llm`); the scripted actor needs nothing
- A Swift 6.1+ toolchain (Linux or macOS) — only for the `client-macos/` tests; macOS 26 + Xcode 26 for building the ScreenCaptureKit service
- The Python side still runs on the standard library only: no new runtime dependencies were added for M2 (HTTP to Ollama and WebSocket framing are stdlib)

## Setup

```powershell
uv sync --all-packages
```

L1 model (verified dev setup keeps weights on the data drive, outside the repo):

```powershell
$env:OLLAMA_MODELS = 'G:\NebulaOne\models'
ollama serve                                    # or the Ollama desktop app on the default port 11434
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

Point the server at a non-default endpoint with `--ollama-url` or `NEBULAONE_OLLAMA_URL` (the dev box uses `http://127.0.0.1:11500`); choose another model with `--model` or `NEBULAONE_L1_MODEL`.

## Tests

```powershell
uv run python -m unittest discover -s server/tests
uv run python -m unittest discover -s client-reference/tests
uv run python -m nebulaone_server.fixture_gen --check
```

Python: **266 tests** (226 server, 40 reference client). Swift: 41 XCTests in `client-macos/`. Shared cross-language fixtures in `fixtures/` are replayed by both sides and checked by `fixture_gen --check`. Everything runs locally from the shell; there is no hosted CI. The default test suite never needs a live model: Ollama is exercised against an in-process HTTP stub, and the WebSocket server is tested over real loopback sockets.

## macOS client (M1, Swift Package)

`client-macos/` is the `NebulaOneClient` Swift Package (Swift 6 language mode, macOS 26 deployment target, no external dependencies). Full details are in [`client-macos/README.md`](client-macos/README.md).

```bash
cd client-macos
swift build
swift test
NEBULAONE_PERF=1 swift test -c release --filter FrameGatePerformanceTests
```

M1 modules:

- `DisplayGeometry` — normalized 0..1000 ↔ display-local pixels ↔ global points, Retina and multi-display (points are the global space), round-half-to-even
- `FrameGate` — changed-frame gate over BGRA frames: 4×4 sub-block signatures per tile, changed tile rects, keyframes on first frame / resolution change / ≥ 50 % changed; in-memory only, nothing written to disk
- `Protocol` + `NDJSONLineBuffer` + `JSONValue` — protocol v1 typed codec and line framing
- `CaptureConfiguration`, `CaptureCoordinator` — 1–30 fps (default 3), idle → running ↔ paused → stopped lifecycle over a `CaptureDriver`
- `ScreenCaptureService` — ScreenCaptureKit driver (macOS only, `#if canImport(ScreenCaptureKit)`)

Cross-language contract cases live in [`fixtures/`](fixtures/README.md): `protocol_v1.json`, `display_cases.json`, `perception_cases.json`. The Python modules are the reference; regenerate with `uv run python -m nebulaone_server.fixture_gen`.

## Server CLI

### `bench` — timings on the virtual desktop

```powershell
uv run nebulaone-server bench --out runs/bench.json           # scripted actor (no model)
uv run nebulaone-server bench --actor llm `
  --ollama-url http://127.0.0.1:11500 `
  --model qwen3:4b-instruct-2507-q4_K_M `
  --out runs/m2_bench.json
```

Runs the five scripted tasks (`notes_hello`, `toggle_dark`, `files_select`, `notes_and_dark`, `dark_mode_roundtrip`) on the deterministic 1440×900 virtual desktop. With `--actor llm` the model drives the desktop step by step (text observation in, DSL action line out); the CLI checks the Ollama endpoint and model and warms the model up (stderr: `model ... warmed up in N ms`) before timing. Reports p50/p95 latency in ms for each clock:

- `observe` — snapshot the desktop (every snapshot is timed; scripted runs take one extra ending snapshot per task)
- `infer` — the actor produces the next complete action line (for the model actor this is the full streaming request until the line arrives)
- `dispatch` — the action line is parsed and applied
- `app_response` — the target app updates its state
- `feedback` — the new state is compared with the previous one
- `transport` — encode → wire → decode an action message

plus **Step latency** (observe → end of step, p50/p95/n). Exit code 0 when all tasks pass, 1 otherwise, 4 when the Ollama endpoint or model is unavailable. `--json` prints the report; `--out` writes it.

Live M2 result (`runs/m2_bench.json`): 5/5 tasks, 21 steps, `infer` p50 212.6 ms / p95 244.1 ms, step p50 212.6 ms / p95 244.2 ms.

### `tasks` — list scripted tasks

```powershell
uv run nebulaone-server tasks
```

### `preflight` — free VRAM and model tiers

```powershell
uv run nebulaone-server preflight
```

Queries `nvidia-smi`, prints total/used/free VRAM and which model tier fits:

| Tier | Model | Needs free | Est. VRAM |
|---|---|---|---|
| A (default) | 3–4B actor Q4 | ≥ 4500 MiB | 4–5.5 GB |
| B | 3B actor + guard + 2B verifier | ≥ 6000 MiB | 5.5–7.5 GB |
| C (stretch) | 7–9B actor Q4 | ≥ 8000 MiB | 7.5–10 GB |

Exit code 0 if a tier fits, 3 if the GPU is unavailable or nothing fits. `--stop-ollama` evicts loaded Ollama models before measuring; `--json` prints the raw plan.

### `serve` — protocol server (WebSocket by default)

```powershell
uv run nebulaone-server serve `
  --transport ws --actor llm `
  --ollama-url http://127.0.0.1:11500 `
  --model qwen3:4b-instruct-2507-q4_K_M

# offline / deterministic demo without a model:
uv run nebulaone-server serve --actor scripted
```

Defaults: `--host 127.0.0.1` (loopback only; `0.0.0.0` is never the default), `--port 8765` (`0` picks a free port and prints it), `--transport ws`, `--actor llm`, `--max-steps 20`. At startup the LLM actor verifies the Ollama endpoint and model and warms the model up, then prints `NebulaOne server listening on ws://127.0.0.1:<port> (protocol v1, actor <model>, runtime ollama (<url>))`. If Ollama is unreachable or the model is missing it exits with code **4** and an actionable message (including `ollama pull <model>`) without binding a port.

Defaults also include `--observation-timeout 10` (seconds to wait for the client's next observation frame in remote-screen mode).

`serve` logs its activity to stderr with timestamps (the banner stays on stdout alone; pass `--quiet` to suppress the log):

```
[15:38:14] client connected from ('127.0.0.1', 61002) session=ce12d54c9256 (ws)
[15:38:14] hello session=ce12d54c9256 client='refclient' platform='windows-ref' displays=1
[15:38:14] text session=ce12d54c9256 goal='Open Settings and turn on dark mode.'
[15:38:14] goal start session=ce12d54c9256 task=toggle_dark max_steps=20
[15:38:14] step 1 observe session=ce12d54c9256 state={"open_windows":[],"focused":null,...}
[15:38:14] step 1 action session=ce12d54c9256: click 57 211 (infer 3.2 ms)
...
[15:38:14] goal done session=ce12d54c9256 task=toggle_dark steps=2 verified=True
[15:38:14] client disconnected session=ce12d54c9256 (ws)
```

Logged events: client connect/disconnect (transport), `hello`, `text` goal, `frame ... observation` (client observation frames), `goal start` (`task=remote-screen` in remote mode), every `step N observe` (compact state) and `step N action` (line + infer time), `goal done` (`steps`, `verified`), `cancel`, and protocol/actor/model errors (`unknown_goal`, `actor_error`, `model_error`, `step_limit`, `observation_timeout`, `busy`, ...).

- `--transport tcp` — the M0 newline-delimited JSON transport (used by tests; kept for local tooling)
- `--transport both` — TCP on `--port` and WebSocket on `--ws-port` (default `--port + 1`)
- WebSocket: one JSON protocol message per text frame, the same schema as protocol v1 (handshake `hello` → `welcome`, `text` goal → streamed `action` lines + terminal `status`)

## L1 actor (M2)

- **Observation:** the actor sends the model a compact text rendering of the virtual desktop — JSON state (`open_windows`, `focused`, `text_focus`, `dark_mode`, `notes_text`, `notes_saved`, `selected_file`) and the accessibility-like element list with ready-to-click normalized coordinates.
- **Multi-turn trace:** each step appends the fresh observation as a user turn and the model's accepted line as an assistant turn, so the model sees the effects of its own actions. The first turn carries the goal; later turns do not repeat it.
- **Streaming:** one `/api/chat` request per step (`stream: true`, `temperature 0`, `num_predict 160`, `stop: ["\n"]`). Chunks are accumulated by `ActionLineExtractor`; the complete line is validated with the DSL parser and emitted as soon as it arrives; anything invalid (prose, code fences, malformed or out-of-range lines) never leaves the actor.
- **Dynamic text:** when the goal quotes exact text, the model copies it verbatim; when the goal asks for composed content ("Type a poem…", "Type a note for Elena that I will be late on Tuesday"), the model writes the text itself in one `type` line, using `\n` escapes for line breaks. The reference client turns each `\n` inside a `type` line into an Enter key press.
- **Open app action:** the DSL has `open "<app name>"` (e.g. `open "Notes"`). In remote-screen mode a goal that names an application ("Open Notes, …", "use Notes", "in TextEdit") makes the session emit `open "<app>"` before the first model step; the client runs `open -a <app>` and waits for the app to become frontmost before observing it. On the virtual desktop, `open` opens the matching window (Notes, Settings/System Settings, Files/Finder).
- **Repair policy:** one corrective retry per step when the model output contains no valid DSL line; still invalid → `ActorError` → server sends `error actor_error`. An unreachable/erroring Ollama endpoint raises immediately as `error model_error` with no retry loop.
- **Loop:** observe → infer → parse/apply → emit `action` → repeat until `done` or `--max-steps`; a goal that matches a scripted task is verified against its predicate and reported in `status.usage` (`task`, `steps`, `verified`). Free-form goals run too, with `task: null, verified: null`.
- **Remote-screen mode (`frame.observation`):** a client can send a `frame` message carrying `observation: {"state": {...}, "a11y": [...]}` (real screen or any external observation). Once a session has received an observation, goals run against the latest client observation instead of the virtual desktop: the session emits an action, then waits for a fresh observation frame (`--observation-timeout`, default 10 s) before the next step; if none arrives it sends `error observation_timeout`. The virtual desktop is not mutated or verified in this mode (`usage: {task: null, verified: null}`, reported as success by the reference client when the stream ends idle).
- **Sessions:** TCP and WebSocket share `NebulaSession`; `stop` / `user_takeover` cancel the running goal, `busy` rejects a second concurrent goal on one session, `ping` → `pong`.

### Model selection on this card (RTX 4070 SUPER, 12 GB; ~7.8 GiB free)

| Model (Ollama, Q4) | Size | 5 scripted tasks (same actor) | Step latency | Verdict |
|---|---|---|---|---|
| `qwen3:4b-instruct-2507-q4_K_M` | 2.5 GB | **5/5**, 21 steps, all `done` | bench p50 212.6 / p95 244.2 ms; WS refclient p50 209.1 / p95 248.2 / max 272.3 ms | **Selected for text-in L1** |
| `hf.co/ggml-org/Qwen2.5-Omni-3B-GGUF:Q4_K_M` | 3.6 GB | **1/5** (`toggle_dark` only; 45 steps; invalid `type` lines and 20-step loops on the others) | p50 186.9 / p95 232.9 ms | Rejected for L1 text actor; kept installed for the future omni (audio/vision) path |

This resolves the plan's open decision ("Qwen2.5-Omni-3B vs another 3–4B"): the Omni 3B emits valid DSL for simple clicks but does not reliably follow multi-step instructions or track state changes in text-only use, so the text L1 actor is `qwen3:4b-instruct-2507-q4_K_M`. Runs are single-run measurements on the dev box (artifacts in `runs/`, gitignored): `runs/m2_bench.json`, `runs/m2_bench_omni.json`, `runs/m2_refclient.json`. Regenerate with the commands above.

## Reference client (test-only CLI)

`nebulaone-refclient` speaks the real protocol over **WebSocket by default** (or `--transport tcp`), so server work is testable without a Mac or a real screen.

```powershell
uv run nebulaone-refclient --port 8765 --task notes_hello
uv run nebulaone-refclient --port 8765 --goal "Open Settings and turn on dark mode."
uv run nebulaone-refclient --port 8765 --task notes_hello --json
uv run nebulaone-refclient --port 8765 --task toggle_dark --transport tcp

# Apply streamed action lines to this Mac's screen (macOS only, opt-in;
# needs Accessibility permission for the terminal)
uv run nebulaone-refclient --port 8765 --task notes_hello --execute
```

Options: `--host` (default `127.0.0.1`), `--port` (default `8765`), `--transport ws|tcp` (default `ws`), `--task <id>` or `--goal <text>`, `--json`, `--timeout` (default 10 s), `--execute` (macOS: post real mouse/keyboard events with CoreGraphics; requires Accessibility permission; unavailable elsewhere), `--observe` (macOS: send real-screen observations from System Events in `frame.observation` so the server plans against the live screen; requires Automation/Accessibility permission). Human output ends with `LATENCY p50=... p95=... steps=N` and `RESULT ok=... steps=...`; with `--execute` each applied line also prints `EXEC <seq>: <line>` (or `EXEC-ERROR`). `--json` includes `transport`, `actions`, `statuses`, `executed`, `observations`, `step_ms` (arrival interval per streamed action line) and `latency` (`p50`, `p95`, `n`). Exit codes: 0 verified (or remote-screen idle) success, 1 protocol/server/connection/timeout/observer/execution error (`unknown_goal`, `actor_error`, `model_error`, `observation_timeout`, `connection_failed`, ...), 2 unknown task id, 3 `--execute` or `--observe` unavailable (non-macOS or missing permission).

**Real-screen loop (`--observe --execute`, macOS only):** the reference client reads the frontmost app's windows, focused role and front-window UI elements through System Events, sends them as `frame.observation` before the goal and after each executed action, and executes returned lines on the real screen. The observer only sees the **frontmost app**, so a command typed into Terminal observes Terminal — there is no "Save button" there. If the goal names an application ("Open Notes, type a poem and save.", "use Notes to write a note to Elena…", "open TextEdit and type a poem"), the server emits `open "<app>"` first and the client runs `open -a <app>` and waits for it to become frontmost before observing — no manual switching needed. Otherwise launch the client after a short delay and switch to that app in the meantime:

```bash
(sleep 4; uv run nebulaone-refclient --host <server-ip> --port 8765 \
  --goal 'Type "Hello, Nebula" into the focused document.' --observe --execute) &
# within 4 s, click the target app (e.g. a TextEdit document) so it becomes frontmost
```

The goal must name controls the observer actually reports. The observation includes `focused_text` (the focused text field's content, up to 240 characters) so the model can see that typing worked; if the model repeats the same action while the observation is unchanged, the server ends the goal without executing it again (`usage.stopped = "repeated_action"`). Goals may also ask for composed content, e.g. `--goal "Type a poem into the focused document."` or `--goal "Type a note for my accountant Elena that I will be late for the meeting on Tuesday"`; the model writes the text itself in a single `type` line with `\n` escapes, which the client executes as Enter key presses. Print the raw observation the server receives with `uv run python -c "import json; from nebulaone_refclient.observer import make_observer; print(json.dumps(make_observer().observe(), indent=2))"`. Grant the terminal Automation permission for System Events and Accessibility (both in System Settings → Privacy & Security). The observer is one accessibility level deep (windows + direct UI elements), not pixels, and is unverified on Mac hardware in this repo's test setup; there is no safety-confirmation gate yet, so keep goals small and watch the screen.

**`--execute` caveat:** the server's actor still observes its virtual desktop, so the normalized coordinates and typed text it emits describe the simulation, not this Mac's real screen. `--execute` is a development/demo switch for seeing the input path work; the real close-the-loop path (Mac frames to the server, Swift executor) is M3/M4.

**Connecting to a server on another machine:** the server binds loopback by default. Start it with `--host 0.0.0.0` (after allowing inbound TCP 8765 in the server firewall), then point the reference client at the server's LAN IP with `--host <server-ip>` (e.g. `uv run nebulaone-refclient --host 192.168.68.68 --port 8765 --task notes_hello`). Ollama and the model stay on the server; the client machine only needs the repo and uv. A client reporting `WebSocket handshake timed out` usually means the server is still bound to `127.0.0.1` or the firewall is dropping the port — check with `Get-NetTCPConnection -State Listen -LocalPort 8765` on the server (expect `0.0.0.0:8765`) and `Test-NetConnection <server-ip> -Port 8765` on the client. Step-by-step instructions, firewall rule, and the no-TLS caveat are in [`QUICKSTART.md`](QUICKSTART.md) and [`client-reference/README.md`](client-reference/README.md).

Live M2 result over WebSocket (`runs/m2_refclient.json`): 5/5 tasks, 21 steps, step latency p50 209.1 ms, p95 248.2 ms, max 272.3 ms.

## Repo layout

```
NebulaOne/
  README.md
  QUICKSTART.md                # start the server and connect a client
  NEBULAONE_PLAN.md            # architecture, hardware budget, milestones M0-M7, risks
  openai-skydive-research.md   # baseline research on the product this replaces
  pyproject.toml               # uv workspace root
  fixtures/                    # shared Python/Swift contract cases (see fixtures/README.md)
    protocol_v1.json
    display_cases.json
    perception_cases.json
  server/                      # Python 3.13 server (Windows), stdlib only
    src/nebulaone_server/
      protocol.py              # schema v1, NDJSON codec, direction checks
      dsl.py                   # action DSL parser
      virtual_desktop.py       # deterministic 1440x900 desktop + 5 tasks
      engine.py                # actor/episode protocol, scripted-v0 actor
      actor.py                 # OllamaActor, prompt/observation builder, streaming ActionLineExtractor
      ollama.py                # stdlib Ollama HTTP client (chat stream, tags, check, warmup)
      session.py               # transport-agnostic NebulaSession (handshake, goal loop, errors)
      transport.py             # M0 asyncio TCP NDJSON server
      ws.py                    # stdlib RFC 6455 WebSocket server + client helper
      bench.py                 # actor-loop bench harness, six clocks + step latency
      vram.py                  # nvidia-smi query, tier plan, Ollama eviction
      display.py               # display geometry reference (mirrors Swift DisplayGeometry)
      perception.py            # frame gate reference (mirrors Swift FrameGate)
      fixture_gen.py           # generates / checks fixtures/
      cli.py                   # bench | preflight | serve | tasks
    tests/
  client-reference/            # Python reference client (test-only, WS default + TCP)
    src/nebulaone_refclient/cli.py
    tests/
  client-macos/                # Swift Package NebulaOneClient (M1: capture + perception reduction)
    Package.swift
    Sources/NebulaOneClient/{Display,Perception,Protocol,Capture}/
    Tests/NebulaOneClientTests/
  models/                      # model notes; weights live outside the repo (G:\NebulaOne\models)
  runs/                        # bench/live artifacts (gitignored, except .gitkeep)
```

## What M0–M2 do not do

- **Text-in actor only:** the L1 observation is the virtual desktop's state + accessibility-like element list, not screen pixels or audio. Omni's audio/vision towers are unused.
- **Virtual desktop vs. remote observation:** by default the actor observes and is verified against the deterministic virtual desktop. The reference client's opt-in `--observe` feeds a real macOS accessibility snapshot (System Events via `osascript`) as `frame.observation`, and `--execute` applies the resulting actions through CoreGraphics; the AppleScript observer and CoreGraphics executor have not yet been verified on Mac hardware here, there is no pixel/vision observation, and the Swift client's own transport/executor/preemption/overlay (M3/M4) and pairing/TLS are not built yet. There is also no confirmation/safety gate on real input yet (M6).
- **No transport security:** no TLS, pairing, device tokens or auth on the WebSocket/TCP endpoints. They bind loopback by default; LAN exposure is M4.
- **No safety layer or audit:** no guard classifier, confirmation requests, action-rate cap enforcement or SQLite audit log yet (M6); `limits.max_actions_per_sec` is advertised in the manifest only.
- **No L2 planner, ASR or TTS.**
- **External model runtime:** `serve`/`bench --actor llm` require a separately running Ollama; the server checks reachability/model and warms the model up, but does not start or manage Ollama itself, and `serve` does not run the VRAM preflight (use `preflight` separately). Multiple clients can connect, but one Ollama instance serializes inference.
- **macOS gap:** the ScreenCaptureKit service has not been compiled or run on macOS yet; the Swift core is verified under Swift 6.1 on Linux, and the capture layer plus the Apple Silicon ≤ 5 ms gate wait for a Mac.

## Docs

- [`QUICKSTART.md`](QUICKSTART.md) — clone-to-running guide: start Ollama and the server, connect the reference client
- [`NEBULAONE_PLAN.md`](NEBULAONE_PLAN.md) — definition, architecture, server tiers, milestones, test discipline, risks
- [`openai-skydive-research.md`](openai-skydive-research.md) — Skydive baseline research
- [`fixtures/README.md`](fixtures/README.md) — shared cross-language contract cases and conventions
- [`client-macos/README.md`](client-macos/README.md) — Swift client package layout, M1 behaviour, verification status
- [`models/README.md`](models/README.md) — L1 model choice, pull commands, weights location

## License

Apache License 2.0 — see [`LICENSE`](LICENSE). Copyright 2026 Tico Internet LLC.
