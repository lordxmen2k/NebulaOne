import Synchronization

/// The minimal surface the coordinator drives. `ScreenCaptureService` implements
/// it on macOS; tests use in-memory doubles.
public protocol CaptureDriver: Sendable {
    func start() async throws
    func stop() async throws
}

/// Capture lifecycle state machine.
///
/// - `idle` -> `start()` -> `running`
/// - `running` -> `pause()` -> `paused` (driver stopped; used when the agent or
///   the user stops control, so no captures are taken or forwarded)
/// - `paused` -> `resume()` -> `running`
/// - any non-stopped state -> `shutdown()` -> `stopped` (terminal)
///
/// Invalid transitions throw `.invalidTransition` and leave the state untouched.
/// If the driver fails, the transition is rolled back (except `shutdown`, which
/// is terminal) and the driver error is rethrown.
public final class CaptureCoordinator: Sendable {
    public enum State: String, Sendable, Equatable {
        case idle
        case running
        case paused
        case stopped
    }

    private let state: Mutex<State>
    private let driver: any CaptureDriver

    public init(driver: any CaptureDriver) {
        self.driver = driver
        self.state = Mutex(.idle)
    }

    public var currentState: State {
        state.withLock { $0 }
    }

    /// True only while the driver is running and frames may be forwarded.
    public var isCapturing: Bool {
        currentState == .running
    }

    public func start() async throws {
        try await transition(action: "start", from: .idle, to: .running) { [driver] in
            try await driver.start()
        }
    }

    public func pause() async throws {
        try await transition(action: "pause", from: .running, to: .paused) { [driver] in
            try await driver.stop()
        }
    }

    public func resume() async throws {
        try await transition(action: "resume", from: .paused, to: .running) { [driver] in
            try await driver.start()
        }
    }

    /// Terminal transition. Stops the driver only when capture is actively running
    /// (a paused or idle coordinator already has its driver stopped).
    public func shutdown() async throws {
        let previous: State = state.withLock { current in
            let old = current
            current = .stopped
            return old
        }
        if previous == .running {
            try await driver.stop()
        }
    }

    private func transition(
        action: String,
        from expected: State,
        to next: State,
        _ work: () async throws -> Void
    ) async throws {
        let moved: Bool = state.withLock { current in
            guard current == expected else { return false }
            current = next
            return true
        }
        guard moved else {
            throw CaptureError.invalidTransition(from: currentState.rawValue, action: action)
        }
        do {
            try await work()
        } catch {
            state.withLock { current in
                if current == next {
                    current = expected
                }
            }
            throw error
        }
    }
}
