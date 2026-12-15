# NebulaOne — Build Plan (local-first, client/server; macOS client, Windows server)

*Decisions (2026-12-15): NebulaOne is the **app**; architecture is **local-first** with a **client/server split**; **first client = macOS**; **all server components run on the Windows GPU machine**; models are **open-weight**, swappable, hosted on the NebulaOne Server. Remote providers are optional escalation only, never required.*

---

## 1. Definition

NebulaOne lets a user talk or type to their computer, watches the screen as a live stream, and operates mouse/keyboard across apps in real time — an open alternative to OpenAI Skydive, running on a server you own with open-weight models.

### Goals

- **Local-first**: by default the server runs on the user's own Windows GPU box and the Mac client connects over the home/office LAN (or loopback when both are on one machine). Nothing leaves the network.
- **Client/server split**: the *server* (Windows) owns all models, routing, memory, safety policy, and audit; the *client* (macOS) owns capture, audio I/O, input injection, overlay, and the local trust anchor.
- **macOS client first** — same target platform as Skydive. A Windows client is a later addition via the same protocol.
- **Human-always-in-control**: client-enforced stop switch, input preemption, dangerous-action confirmation, action-rate cap.
- **Swappable models**: any role can point at a local model or an OpenAI-compatible endpoint if the user opts in.

### Non-goals (v1)

- Pretraining or training a foundation model.
- Hosting a public multi-tenant service.
- Running 27B-class models on the 12 GB dev GPU (see §4).
- Windows or Linux clients in v1 (protocol stays client-agnostic).

---

## 2. Baselines

### Server host (Windows) — measured 2026-12-15

| Component | Measured |
|---|---|
| GPU | NVIDIA GeForce RTX 4070 SUPER, **12,282 MiB** VRAM (driver 610.60) |
| VRAM free at rest | **7,793 MiB free / 4,205 MiB in use** by Windows desktop + apps (Chrome, Firefox, Teams, etc.) |
| CPU | Intel Core i7-14700F, 20 cores / 28 threads |
| RAM | 31.7 GB total, **10.7 GB free** at probe time |
| Disk | **G: 617.3 GB free** (use `G:\NebulaOne\models`), C: 83.7 GB free |
| Toolchains | Python 3.14 + uv, Node/npm, Rust/cargo, git, Docker, Ollama (running), WSL2 Ubuntu |

**Budget rule:** plan for **~7.5–9 GB usable VRAM** under normal desktop load, not the full 12 GB. The server preflights free VRAM before loading and fails with an actionable message instead of OOM-ing.

**Toolchain caution:** Python 3.14 likely lacks wheels for parts of the ML/audio stack (ctranslate2/faster-whisper, etc.). Pin the server project to **Python 3.12 or 3.13 via uv** (uv/3.13 is installed). Model hosting goes through Ollama/llama.cpp HTTP, so Python only needs `fastapi`, `websockets`, HTTPX and audio helpers.

### Client host (macOS) — confirmed 2026-12-15

- Target: **Apple Silicon, macOS 26+** (deployment target macOS 26; Swift 6; ScreenCaptureKit, SwiftUI/AppKit, VideoToolbox hardware encoding). No legacy fallbacks needed.
- Permissions needed: **Screen Recording**, **Accessibility** (input injection), **Microphone** (voice), optional **Input Monitoring** (global hotkeys).
- **Development constraint:** the current Windows workspace cannot compile or run Swift. The Swift client is authored here as a Swift Package / Xcode project, and built/tested on a Mac (`swift build`, `swift test` — offline from git and shell, no hosted CI). A **Windows reference client** (Python, protocol-conformance only, no product UI) lives in-repo so server work and protocol tests proceed on this machine.

---

## 3. Architecture

```
┌────────────────────── NebulaOne Client (macOS, Swift) ──────────────────────┐
│ ScreenCaptureKit capture (changed frames) · AVAudioEngine mic/speaker       │
│ CGEvent executor · SwiftUI/AppKit click-through overlay · menu-bar app       │
│ LOCAL TRUST ANCHOR: kill switch (Esc×2), CGEventTap input preemption,        │
│ blocked-verb confirm dialog, max actions/sec, permission scopes             │
└───────────────────────────────────┬───────────────────────────────────────────┘
          LAN by default (Wi-Fi 6 / Ethernet), pairing + TLS; loopback optional
┌───────────────────────────────────┴───────────────────────────────────────────┐
│              NebulaOne Server (Windows GPU box: owns all models)             │
│ L0 tile-diff gate (CPU) · L1 actor (3B omni-VLA, GPU) · L2 planner            │
│ (optional remote OpenAI-compatible) · ASR/TTS (CPU) · guard · audit ·        │
│ session memory · capability registry · pairing/TLS endpoint                  │
└───────────────────────────────────────────────────────────────────────────────┘
```

### Server (Windows)
- Model hosting and inference; prompt assembly; action-DSL emission (streamed line-by-line).
- Role routing: L1 actor always local; L2 planner optional (local if it fits, else remote endpoint the user configures).
- Safety policy, guard classification, confirmation requests, audit log (SQLite), token/latency accounting.
- Protocol endpoint: WebSocket control (+ WebRTC media later), discovery (mDNS/Bonjour or manual `host:port` + pairing code), TLS with pinned self-signed cert.
- Runs as a tray app / Windows service; loopback-first but LAN mode is the product mode for the Mac client.

### Client (macOS, Swift)
- **Capture:** ScreenCaptureKit (`SCStream` + `SCContentFilter`), 2–5 fps default (up to 30 in fastest mode), changed-frame/tile-diff on-device, downscale, timestamp; multi-display and Retina scale aware.
- **Audio:** `AVAudioEngine` input (16 kHz mono, Opus/PCM frames), output playback of TTS frames; VAD on-device to gate upload; mute toggle.
- **Execution:** `CGEvent` mouse/keyboard (move, click, drag, scroll, type, key combos, app activation); coordinate mapping from server's **normalized 0–1000 space** to points/pixels across mixed-DPI displays.
- **Preemption:** `CGEventTap` (listen-only) detects physical mouse/keyboard input and cancels in-flight agent actions; **Esc×2 within 1 s** stops; menu-bar **Stop**.
- **Overlay:** borderless, click-through, always-on-top `NSWindow` per display (text notes, pointer ring, simple drawings).
- **Accessibility tree:** `AXUIElement` snapshot of focused window elements (bounds, role, title) sent alongside frames to cut pixel guessing.
- **Config:** Keychain for device token/certs; settings for server address, pairing, permissions, custom instructions, speed.

### Protocol (first cut)
- Handshake: `hello {client_id, proto_ver, platform:"macos", displays:[{id, bounds_pt, scale, bounds_px, origin}], capabilities:{screen, mic, speaker, input, overlay, a11y}}` → `welcome {session_id, server_manifest}`.
- Client→server: `frame {ts, display_id, keyframe?, tiles, crop_jpeg, a11y?}`, `audio_ul`, `text`, `user_takeover`, `confirm_response`, `ping`.
- Server→client: `action {line}` (streamed), `overlay {draw|text|clear}`, `audio_dl`, `confirm_request`, `status`, `stop`.
- Coordinates: all actions in **normalized 0–1000** per display; client converts. Monotonic client timestamps; latest-frame-wins; `user_takeover` requires server to re-request control.
- v0 transport: WebSocket + JPEG/PNG crops. v1: WebRTC media + data channels (Opus audio, H.264/HEVC via VideoToolbox) for stream-native latency.
- Security: pairing code + per-device token; TLS (pinned self-signed on LAN); server never binds `0.0.0.0` unless LAN mode explicitly enabled; UI shows a persistent "screen sharing active" indicator on the Mac.

### v0 reference client (Windows, test-only)
- Python CLI: generates synthetic frames or captures the Windows desktop, speaks the protocol, executes received actions on Windows. Exists purely so server/protocol/safety tests run on this box without a Mac. Not shipped.

---

## 4. What the server can realistically run on this hardware

All VRAM/latency values are **planning estimates** to be verified in M0/M2. Base: RTX 4070 SUPER 12 GB, ~7.8–9 GB usable.

| Tier | Role(s) | Model examples | Quant | Est. VRAM | Est. step latency | Verdict |
|---|---|---|---|---|---|---|
| **A. Lean — default** | L1 actor (screen→action); CPU for ASR/TTS/VAD | **Qwen2.5-Omni-3B** (or a 3–4B GUI VLA) | Q4_K_M / Q5 | ~2.5–3.5 GB + 1–2 GB image/KV ≈ **4–5.5 GB** | ~250–500 ms/step with region crops | ✅ **Primary target** |
| **B. Comfortable** | A + guard classifier + small verifier | Qwen2.5-Omni-3B + Qwen3Guard-0.6B (or Llama-Guard-1B) + 2B verifier | Q4 | **~5.5–7.5 GB** | ~300–600 ms | ✅ if VRAM free |
| **C. Stretch** | Bigger single actor | **Qwen2.5-Omni-7B** (Q4 ~5–6 GB + KV/img) or **UI-Mate-9B** Q4 | Q4 | **~7.5–10 GB** | ~0.5–1.2 s/step | ⚠️ Only with GPU-heavy apps closed; slower; accuracy better |
| **D. Server-only, not here** | Planner / frontier open agents | UI-Mate-27B, Qwen-UI-Agent-27B, UI-Venus-2-27B, 30B-A3B MoE omni | Q4 | **16–24 GB+** | — | ❌ Not on 12 GB → optional remote OpenAI-compatible endpoint |
| **E. CPU offload** | 27B in system RAM | any 27B Q4 | — | ~16 GB RAM | ~1–3 tok/s | ❌ Unusable for real-time; skip |

### CPU-side services (keep off the GPU to save VRAM)
- **VAD** on the Mac client (Silero/WebRTC VAD) — gate upload, save tokens.
- **ASR:** faster-whisper small / distil-small, or SenseVoice via sherpa-onnx — i7-14700F handles these in real time.
- **TTS:** Piper or Kokoro-ONNX on CPU (~low latency, a few hundred MB RAM); streamed to the Mac client for playback.
- **Guard:** prompt-injection classifier (small DeBERTa-class ONNX) on CPU; rules first, model second.
- **L0 gate:** tile-diff/keyframe policy on the Mac client (~4–5 ms/frame).

### Latency budget for Tier A (planning estimate, Mac client → Windows server over LAN)
| Stage | Budget |
|---|---|
| Capture + tile-diff + crop (Mac) | 15–25 ms |
| Encode + LAN transport (1–2 Mbps changed crops, Wi-Fi 6) | 5–15 ms |
| Prefill (512–768 px crop, ~300–800 tokens) | 80–250 ms |
| Decode 10–25 token action line | 80–200 ms |
| Transport back + `CGEvent` execution (Mac) | 5–15 ms |
| **Total per step** | **~200–500 ms** |

Streaming matters: the server streams action lines as they decode and the client executes each complete line immediately — no round trip between actions.

### Concurrency
- 12 GB serves **1 interactive Mac client comfortably**; a 2nd client only with Tier A and tiny contexts.

### Disk
- Model weights on **G:** (617 GB free). Tier A weights ~2.5–4 GB; keep 1–2 alternatives (~15 GB total); C: is too tight for weights.

### Contingency triggers
| If… | Then… |
|---|---|
| 3B accuracy too low on real tasks | Add a11y-tree grounding + verify-after-action; enable optional L2 remote endpoint for planning; try Tier C with apps closed |
| OOM at load or during long sessions | Server preflight: query free VRAM, `ollama stop` other models, refuse with actionable message; cap context/image tokens |
| Latency > 500 ms median | Shrink crop resolution, cap decode length (short DSL), switch to Q4, speculative decoding / smaller model; compare Wi-Fi vs Ethernet |
| Want 9B-class locally, comfortably | Upgrade path: 16 GB card → 7–9B; 24 GB → 9B+guard; 32 GB → 9B+MoE; 48–96 GB → 27B planners |
| User has weaker hardware | Mac client can pair with the LAN server; or a remote OpenAI-compatible endpoint (opt-in) |

---

## 5. Milestones and acceptance gates

| # | Milestone | Where | Est. | Acceptance criteria |
|---|---|---|---|---|
| **M0** | Repo skeleton, protocol schema, bench harness, VRAM preflight, Windows reference client | Windows | 1–2 days | `bench` runs scripted tasks on virtual desktop, prints p50/p95 per clock; preflight reports free VRAM; schema round-trip tests pass |
| **M1** | macOS capture + perception reduction (Swift Package) | Mac | ~1 week | ScreenCaptureKit 2–5 fps changed frames; tile-diff ≤5 ms/frame on M-series; Retina/multi-display normalization; no captures written to disk; pause when stopped |
| **M2** | Server L1 actor loop (Tier A, text in) + WS server | Windows | ~1–2 weeks | Qwen2.5-Omni-3B Q4 via Ollama/llama.cpp emits valid DSL; streamed action lines; ≤500 ms/step median on virtual desktop with reference client; 5/5 scripted tasks |
| **M3** | macOS executor + preemption + overlay | Mac | ~1 week | Real CGEvent mouse/keyboard/scroll/type; CGEventTap preemption; Esc×2 stops <100 ms; click-through overlay pointer/notes clears cleanly |
| **M4** | Mac client ↔ Windows server over LAN | Both | ~1 week | Pairing + TLS; handshake/capabilities; reconnect mid-session; end-to-end scripted task passes from Mac to server |
| **M5** | Voice path | Both | ~1 week | Mac mic → VAD → streaming ASR (server CPU) → actions; TTS streamed back and played; barge-in; mute; text/voice switch |
| **M6** | Safety gate + audit + optional L2 | Windows | ~1–2 weeks | Dangerous verbs pause for local Mac confirm; injection test corpus passes; every action logged to SQLite; L2 endpoint optional, timeout falls back to L1 |
| **M7** | Packaging + eval | Both | ~2 weeks | Server tray app/service on Windows; Mac menu-bar app + onboarding for Screen Recording/Accessibility/Mic; OSWorld-Verified subset / LAN latency report recorded; README + quickstart |

---

## 6. Test and measurement discipline

- Server tests (Python, run on Windows): tile-diff logic (shared reference impl), DSL parser, streaming action order, safety policy, protocol codec, reconnect, auth/pairing.
- Client tests (Swift XCTest, run on Mac via `swift test`): coordinate mapping (Retina, multi-display mixed DPI), overlay geometry, preemption state machine, capture diff.
- Contract tests: recorded protocol fixtures replay against server on Windows and client on Mac — both sides run offline from git and shell.
- Every bench logs six clocks: **observe, transport, infer, dispatch, app-response, feedback**.
- All checks run locally (no hosted CI). Missing measurements = GAP, never 0.

---

## 7. Repo layout (planned)

```
NebulaOne/
  README.md
  NEBULAONE_PLAN.md
  openai-skydive-research.md
  server/                    # Python (uv, 3.12/3.13) — Windows
    pyproject.toml
    src/nebulaone_server/{protocol, engine, models, safety, api, bench}
    tests/
  client-macos/              # Swift Package / Xcode — macOS
    Package.swift
    Sources/NebulaOneClient/{Capture, Audio, Input, Overlay, Net, Guard, UI}
    Tests/NebulaOneClientTests/
  client-reference/          # Python CLI reference client — Windows test-only
  models/                    # server model configs (weights: G:\NebulaOne\models)
  runs/                      # bench output; gitignored
```

---

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| No macOS environment in the current Windows workspace | Windows reference client keeps server work unblocked; Swift Package structured for `swift build`/`swift test` on the Mac; protocol fixtures shared by both sides |
| Only ~7.8 GB VRAM free under normal load | Tier A budget 4–5.5 GB; VRAM preflight + evict idle models; document closing GPU apps |
| 3B accuracy on long tasks | a11y-tree grounding, verify-after-action, optional L2 endpoint, Tier C mode |
| Prompt injection via on-screen content | Treat screen text as untrusted; blocked verbs need local confirm; injection test corpus |
| LAN latency / Wi-Fi jitter | Streaming action lines; latest-frame-wins; recommend Ethernet/5–6 GHz; show measured latency in UI |
| LAN server = remote control surface | Pairing + TLS, per-device tokens, Keychain storage, explicit LAN enable, never internet-exposed (VPN for remote) |
| macOS permission/onboarding friction (TCC prompts, API changes between macOS versions) | Client onboarding wizard with per-permission explanations; test on the target macOS version |
| Model weight licensing | Prefer Apache-2.0/MIT (Qwen2.5-Omni, UI-TARS-1.5-7B, OpenCUA); avoid CC-BY-NC defaults |

---

## 9. Open decisions

- ~~Target Mac specifics~~ — **resolved: Apple Silicon, macOS 26+**.
- ~~L1 model final choice: Qwen2.5-Omni-3B vs another 3–4B GUI VLA — decide by M2 bench on this card~~ — **resolved by the M2 bench (2026-12-15): `qwen3:4b-instruct-2507-q4_K_M` for the text-in L1 actor (5/5 tasks, step p50 ~209–213 ms); `Qwen2.5-Omni-3B` Q4 scored 1/5 with the same actor and stays installed for the later omni (audio/vision) path.**
- Whether Tier C (7–9B) is a selectable "Quality" mode from day one or deferred.
- Remote L2 default: off; ship config only.
