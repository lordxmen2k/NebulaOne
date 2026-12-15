import Foundation
import XCTest
@testable import NebulaOneClient

/// M1 acceptance gate: tile diff <= 5 ms per frame at 3024 x 1964 BGRA (Retina 14").
///
/// Runs only when `NEBULAONE_PERF=1` is set, and is meaningful in release builds:
///
///     NEBULAONE_PERF=1 swift test -c release --filter FrameGatePerformanceTests
final class FrameGatePerformanceTests: XCTestCase {
    func testTileDiffMedianUnderFiveMillisecondsAtRetinaResolution() throws {
        guard ProcessInfo.processInfo.environment["NEBULAONE_PERF"] == "1" else {
            throw XCTSkip("set NEBULAONE_PERF=1 and run `swift test -c release` to run the performance gate")
        }
        let width = 3024
        let height = 1964
        let stride = width * 4
        var bytes = [UInt8](repeating: 0, count: stride * height)
        for y in 0..<height {
            let row = y * stride
            for x in 0..<width {
                let p = row + x * 4
                bytes[p] = UInt8(x & 0xff)
                bytes[p + 1] = UInt8(y & 0xff)
                bytes[p + 2] = 64
                bytes[p + 3] = 255
            }
        }

        let gate = FrameGate(config: TileConfig.standard)
        let clock = ContinuousClock()
        let iterations = 12
        var timings: [Double] = []
        for iteration in 0..<iterations {
            // Paint a new white 240x160 block each iteration so changed tiles are detected.
            let ox = 200 + iteration * 160
            let oy = 300 + iteration * 90
            for y in oy..<min(oy + 160, height) {
                let row = y * stride
                for x in ox..<min(ox + 240, width) {
                    let p = row + x * 4
                    bytes[p] = 255
                    bytes[p + 1] = 255
                    bytes[p + 2] = 255
                }
            }
            let start = clock.now
            let result: GateResult = try bytes.withUnsafeBytes { raw in
                let base = try XCTUnwrap(raw.baseAddress)
                return try gate.evaluate(
                    width: width,
                    height: height,
                    bytesPerRow: stride,
                    baseAddress: UnsafeRawPointer(base)
                )
            }
            let elapsed = clock.now - start
            let ms = Double(elapsed.components.seconds) * 1000.0
                + Double(elapsed.components.attoseconds) / 1e15
            timings.append(ms)
            if iteration == 0 {
                XCTAssertTrue(result.keyframe, "first frame must be a keyframe")
            } else {
                XCTAssertFalse(result.tiles.isEmpty, "iteration \(iteration) should detect the changed block")
            }
        }

        let sorted = timings.sorted()
        let median = sorted[sorted.count / 2]
        let maxValue = sorted.last ?? 0
        print(String(
            format: "tile diff %dx%d BGRA: median %.3f ms, max %.3f ms over %d frames",
            width, height, median, maxValue, iterations
        ))
        XCTAssertLessThanOrEqual(median, 5.0, "tile diff median must be <= 5 ms per frame on Apple Silicon")
    }
}
