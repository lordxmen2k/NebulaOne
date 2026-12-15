import XCTest
@testable import NebulaOneClient

private enum FakeDriverError: Error, Equatable {
    case startFailed
    case stopFailed
}

private actor FakeDriver: CaptureDriver {
    private(set) var startCalls = 0
    private(set) var stopCalls = 0
    private var failStart = false
    private var failStop = false

    func setFailStart(_ value: Bool) {
        failStart = value
    }

    func setFailStop(_ value: Bool) {
        failStop = value
    }

    func start() async throws {
        startCalls += 1
        if failStart {
            failStart = false
            throw FakeDriverError.startFailed
        }
    }

    func stop() async throws {
        stopCalls += 1
        if failStop {
            failStop = false
            throw FakeDriverError.stopFailed
        }
    }
}

final class CaptureCoordinatorTests: XCTestCase {
    private func assertInvalidTransition(
        _ coordinator: CaptureCoordinator,
        action: String,
        from: String,
        file: StaticString = #filePath,
        line: UInt = #line,
        _ body: () async throws -> Void
    ) async {
        do {
            try await body()
            XCTFail("expected invalidTransition for \(action)", file: file, line: line)
        } catch let error as CaptureError {
            XCTAssertEqual(error, .invalidTransition(from: from, action: action), file: file, line: line)
        } catch {
            XCTFail("unexpected error: \(error)", file: file, line: line)
        }
    }

    func testLifecycleCallsDriverAndUpdatesState() async throws {
        let driver = FakeDriver()
        let coordinator = CaptureCoordinator(driver: driver)
        XCTAssertEqual(coordinator.currentState, .idle)
        XCTAssertFalse(coordinator.isCapturing)

        try await coordinator.start()
        XCTAssertEqual(coordinator.currentState, .running)
        XCTAssertTrue(coordinator.isCapturing)
        var count = await driver.startCalls
        XCTAssertEqual(count, 1)

        try await coordinator.pause()
        XCTAssertEqual(coordinator.currentState, .paused)
        XCTAssertFalse(coordinator.isCapturing)
        count = await driver.stopCalls
        XCTAssertEqual(count, 1)

        try await coordinator.resume()
        XCTAssertEqual(coordinator.currentState, .running)
        XCTAssertTrue(coordinator.isCapturing)
        count = await driver.startCalls
        XCTAssertEqual(count, 2)

        try await coordinator.shutdown()
        XCTAssertEqual(coordinator.currentState, .stopped)
        XCTAssertFalse(coordinator.isCapturing)
        count = await driver.stopCalls
        XCTAssertEqual(count, 2)
    }

    func testInvalidTransitionsThrowAndLeaveStateUntouched() async throws {
        let driver = FakeDriver()
        let coordinator = CaptureCoordinator(driver: driver)

        await assertInvalidTransition(coordinator, action: "pause", from: "idle") { try await coordinator.pause() }
        await assertInvalidTransition(coordinator, action: "resume", from: "idle") { try await coordinator.resume() }
        XCTAssertEqual(coordinator.currentState, .idle)

        try await coordinator.start()
        await assertInvalidTransition(coordinator, action: "start", from: "running") { try await coordinator.start() }
        await assertInvalidTransition(coordinator, action: "resume", from: "running") { try await coordinator.resume() }
        XCTAssertEqual(coordinator.currentState, .running)

        try await coordinator.pause()
        await assertInvalidTransition(coordinator, action: "start", from: "paused") { try await coordinator.start() }
        await assertInvalidTransition(coordinator, action: "pause", from: "paused") { try await coordinator.pause() }
        XCTAssertEqual(coordinator.currentState, .paused)

        try await coordinator.shutdown()
        await assertInvalidTransition(coordinator, action: "start", from: "stopped") { try await coordinator.start() }
        await assertInvalidTransition(coordinator, action: "resume", from: "stopped") { try await coordinator.resume() }
        await assertInvalidTransition(coordinator, action: "pause", from: "stopped") { try await coordinator.pause() }
        XCTAssertEqual(coordinator.currentState, .stopped)

        let starts = await driver.startCalls
        let stops = await driver.stopCalls
        XCTAssertEqual(starts, 1)
        // pause() stopped the driver once; shutdown() from paused does not stop it again.
        XCTAssertEqual(stops, 1)
    }

    func testDriverStartFailureRollsBack() async throws {
        let driver = FakeDriver()
        let coordinator = CaptureCoordinator(driver: driver)
        await driver.setFailStart(true)

        do {
            try await coordinator.start()
            XCTFail("expected start to throw")
        } catch let error as FakeDriverError {
            XCTAssertEqual(error, .startFailed)
        }
        XCTAssertEqual(coordinator.currentState, .idle)
        XCTAssertFalse(coordinator.isCapturing)

        // A retry succeeds and the coordinator is usable afterwards.
        try await coordinator.start()
        XCTAssertEqual(coordinator.currentState, .running)
        let starts = await driver.startCalls
        XCTAssertEqual(starts, 2)
    }

    func testDriverPauseFailureRollsBackToRunning() async throws {
        let driver = FakeDriver()
        let coordinator = CaptureCoordinator(driver: driver)
        try await coordinator.start()
        await driver.setFailStop(true)

        do {
            try await coordinator.pause()
            XCTFail("expected pause to throw")
        } catch let error as FakeDriverError {
            XCTAssertEqual(error, .stopFailed)
        }
        XCTAssertEqual(coordinator.currentState, .running)
        XCTAssertTrue(coordinator.isCapturing)

        // Pause can be retried.
        try await coordinator.pause()
        XCTAssertEqual(coordinator.currentState, .paused)
        let stops = await driver.stopCalls
        XCTAssertEqual(stops, 2)
    }

    func testShutdownFromPausedAndIdleDoesNotStopDriverAgain() async throws {
        let idleDriver = FakeDriver()
        let idleCoordinator = CaptureCoordinator(driver: idleDriver)
        try await idleCoordinator.shutdown()
        XCTAssertEqual(idleCoordinator.currentState, .stopped)
        let idleStops = await idleDriver.stopCalls
        XCTAssertEqual(idleStops, 0)

        let driver = FakeDriver()
        let coordinator = CaptureCoordinator(driver: driver)
        try await coordinator.start()
        try await coordinator.pause()
        try await coordinator.shutdown()
        XCTAssertEqual(coordinator.currentState, .stopped)
        let stops = await driver.stopCalls
        XCTAssertEqual(stops, 1)

        // Shutdown is idempotent and terminal.
        try await coordinator.shutdown()
        let stopsAgain = await driver.stopCalls
        XCTAssertEqual(stopsAgain, 1)
        XCTAssertEqual(coordinator.currentState, .stopped)
    }

    func testShutdownWhenRunningStopsDriver() async throws {
        let driver = FakeDriver()
        let coordinator = CaptureCoordinator(driver: driver)
        try await coordinator.start()
        try await coordinator.shutdown()
        XCTAssertEqual(coordinator.currentState, .stopped)
        let stops = await driver.stopCalls
        XCTAssertEqual(stops, 1)
    }
}

final class CaptureConfigurationTests: XCTestCase {
    func testDefaultsSitInTheM1Band() throws {
        let config = try CaptureConfiguration()
        XCTAssertEqual(config.fps, 3)
        XCTAssertTrue((2...5).contains(config.fps), "default fps must be in the 2-5 fps M1 band")
        XCTAssertFalse(config.showsCursor)
        XCTAssertEqual(config.tileConfig, TileConfig.standard)
        XCTAssertEqual(config.frameIntervalSeconds, 1.0 / 3.0, accuracy: 1e-12)
    }

    func testFPSRangeIsEnforced() throws {
        XCTAssertNoThrow(try CaptureConfiguration(fps: 1))
        XCTAssertNoThrow(try CaptureConfiguration(fps: 30))
        XCTAssertNoThrow(try CaptureConfiguration(fps: 2))
        XCTAssertNoThrow(try CaptureConfiguration(fps: 5))
        for bad in [0, -1, 31, 120] {
            XCTAssertThrowsError(try CaptureConfiguration(fps: bad)) { error in
                XCTAssertEqual(error as? CaptureError, .invalidFPS(bad))
            }
        }
    }

    func testFrameIntervalFollowsFPS() throws {
        XCTAssertEqual(try CaptureConfiguration(fps: 4).frameIntervalSeconds, 0.25, accuracy: 1e-12)
        XCTAssertEqual(try CaptureConfiguration(fps: 30).frameIntervalSeconds, 1.0 / 30.0, accuracy: 1e-12)
    }
}
