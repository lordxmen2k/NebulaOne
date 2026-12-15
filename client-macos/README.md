# client-macos/

The first NebulaOne client: a native macOS 26+ (Apple Silicon) Swift app.
Milestone 1 delivers the Swift Package `NebulaOneClient` — screen capture and
perception reduction — with no UI yet.

- Swift 6 language mode, deployment target macOS 26 (`Package.swift`: tools 6.0,
  `platforms: [.macOS("26.0")]`), no external dependencies.

## Layout

```
Package.swift
Sources/NebulaOneClient/
  Display/DisplayGeometry.swift      # normalized 0..1000 <-> local px / global pt, multi-display, Retina
  Perception/FrameGate.swift         # changed-frame gate: tile diff over BGRA frames, keyframes, in-memory only
  Protocol/JSONValue.swift           # Sendable JSON tree for free-form fields
  Protocol/Protocol.swift            # protocol v1 messages: typed decode/validate, encode, NDJSON lines
  Protocol/NDJSONLineBuffer.swift    # incremental line framing (partial reads, CRLF, blank lines, size limit)
  Capture/CaptureConfiguration.swift # fps (default 3, range 1-30), cursor flag, tile config
  Capture/CaptureCoordinator.swift   # idle -> running <-> paused -> stopped state machine over CaptureDriver
  Capture/ScreenCaptureService.swift # ScreenCaptureKit driver (macOS only, `#if canImport(ScreenCaptureKit)`)
Tests/NebulaOneClientTests/
  Fixtures.swift                     # loads <repo>/fixtures via #filePath
  DisplayGeometryTests.swift         # replays fixtures/display_cases.json + validation
  FrameGateTests.swift               # replays fixtures/perception_cases.json + validation
  ProtocolTests.swift                # replays fixtures/protocol_v1.json, JSONValue types, NDJSON framing
  CaptureTests.swift                 # coordinator state machine, config validation
  FrameGatePerformanceTests.swift    # release-only 5 ms/frame gate at 3024x1964 BGRA
```

## M1 behaviour

- **Capture (macOS)**: `ScreenCaptureService` discovers every display via
  `SCShareableContent`, streams at `configuration.fps` (default 3 fps, the 2–5
  fps target band) in 32BGRA at native pixel size (`SCDisplay` dimensions are
  in points; `SCContentFilter.pointPixelScale` converts to pixels), and
  publishes each `DisplayInfo` manifest (id `main` for the primary display,
  `display-<id>` otherwise). Cursor is hidden by default so pointer motion does
  not create false tile changes.
- **Perception**: every delivered frame passes through an in-memory `FrameGate`.
  Frames with no changed tiles are dropped; keyframes and changed tile lists are
  emitted to `onFrame` as `CapturedFrame`. A resolution change or `reset()`
  forces the next frame to be a keyframe.
- **No captures written to disk**: only tile signatures (48 bytes per tile) are
  retained in memory; the capture path has no file APIs.
- **Pause when stopped**: `CaptureCoordinator` stops the driver on `pause()`
  (server stop / user takeover / kill switch) and on `shutdown()`, and refuses
  to resume until `resume()` is called from `paused`.
- **Display normalization**: actions map per display in normalized 0..1000 to
  display-local pixels and global points (pixel centers). `hello` display
  descriptors come from `DisplayInfo.descriptor`.

## Build and test

Verification on this Windows-only box used a Swift 6.1 toolchain inside WSL
Ubuntu 24.04 (x86_64), building the package from `/mnt/g/Projects/NebulaOne/client-macos`:

```bash
swift build
swift test
NEBULAONE_PERF=1 swift test -c release --filter FrameGatePerformanceTests
```

On the Mac (macOS 26, Xcode 26 / Swift 6.2 toolchain) run the same commands in
`client-macos/` with `swift build` / `swift test`. The tests locate
`<repo>/fixtures/` relative to `#filePath`, so run them from a full checkout.

### Verification status

- Verified (Linux, Swift 6.1, x86_64): `swift build` clean; `swift test` 41 tests,
  0 failures (performance gate skipped unless `NEBULAONE_PERF=1`); release perf
  gate measured **median 0.254 ms, max 0.362 ms** per 3024×1964 BGRA frame.
- **Not yet verified (needs a Mac)**: compiling `ScreenCaptureService.swift`
  against `ScreenCaptureKit`/`AppKit`/`CoreMedia` (the file is excluded on Linux
  by `#if canImport(ScreenCaptureKit)`), real capture on macOS 26 (TCC
  permissions, frame cadence, pause/resume against real streams), and the
  ≤ 5 ms gate on Apple Silicon specifically. The x86_64 timing is a sanity
  reference, not the M1 gate result.

## Not in M1

- Overlay, `CGEvent` execution, input preemption, TTS/ASR (M3/M5)
- Network transport, pairing, TLS, reconnect (M4) — the protocol codec and
  `hello` manifest are ready, but nothing opens a socket yet. When M4 lands,
  the app will connect to `ws://<server-ip>:8765` (loopback by default on the
  server; see `../QUICKSTART.md` for exposing the server to another machine).
  Until then, remote connections are made with the Python reference client
  (`../client-reference/README.md`).
- Menu-bar app / onboarding UI (M3/M7)
