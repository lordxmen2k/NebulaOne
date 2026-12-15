import XCTest
@testable import NebulaOneClient

final class FrameGateTests: XCTestCase {
    private struct Fixture {
        let frames: [String: [String: Any]]
        let cases: [[String: Any]]
    }

    private func loadFixture() throws -> Fixture {
        let root = try XCTUnwrap(try Fixtures.json("fixtures/perception_cases.json") as? [String: Any])
        return Fixture(
            frames: try XCTUnwrap(root["frames"] as? [String: [String: Any]]),
            cases: try XCTUnwrap(root["cases"] as? [[String: Any]])
        )
    }

    private func decodeFrame(_ spec: [String: Any]) throws -> (width: Int, height: Int, stride: Int, bytes: [UInt8]) {
        let width = try XCTUnwrap(Fixtures.int(spec["width"]))
        let height = try XCTUnwrap(Fixtures.int(spec["height"]))
        let stride = try XCTUnwrap(Fixtures.int(spec["stride"]))
        let base64 = try XCTUnwrap(spec["bgra_b64"] as? String)
        let data = try XCTUnwrap(Data(base64Encoded: base64))
        XCTAssertEqual(data.count, stride * height)
        return (width, height, stride, [UInt8](data))
    }

    func testFixtureCasesReplay() throws {
        let fixture = try loadFixture()
        XCTAssertGreaterThan(fixture.cases.count, 10)
        var sawKeyframe = false
        var sawTiles = false
        var sawQuiet = false

        for item in fixture.cases {
            let name = try XCTUnwrap(item["name"] as? String)
            let config = try XCTUnwrap(item["config"] as? [String: Any])
            let tileConfig = try TileConfig(
                tileSize: try XCTUnwrap(Fixtures.int(config["tile_size"])),
                threshold: try XCTUnwrap(Fixtures.int(config["threshold"])),
                keyframeFraction: try XCTUnwrap(Fixtures.number(config["keyframe_fraction"]))
            )
            let gate = FrameGate(config: tileConfig)
            let steps = try XCTUnwrap(item["steps"] as? [[String: Any]])
            for (index, step) in steps.enumerated() {
                let label = "\(name) step \(index)"
                let op = try XCTUnwrap(step["op"] as? String)
                if op == "reset" {
                    gate.reset()
                    continue
                }
                XCTAssertEqual(op, "evaluate", label)
                let frameName = try XCTUnwrap(step["frame"] as? String, label)
                let frameSpec = try XCTUnwrap(fixture.frames[frameName], label)
                let frame = try decodeFrame(frameSpec)
                let result = try gate.evaluate(
                    width: frame.width,
                    height: frame.height,
                    data: frame.bytes,
                    bytesPerRow: frame.stride
                )
                let expect = try XCTUnwrap(step["expect"] as? [String: Any], label)
                XCTAssertEqual(result.keyframe, try XCTUnwrap(expect["keyframe"] as? Bool), label)
                let rawTiles = try XCTUnwrap(expect["tiles"] as? [Any], label)
                let expectedTiles: [TileRect] = try rawTiles.map { raw in
                    let parts = try XCTUnwrap(raw as? [Any], label)
                    XCTAssertEqual(parts.count, 4, label)
                    return TileRect(
                        x: try XCTUnwrap(Fixtures.int(parts[0])),
                        y: try XCTUnwrap(Fixtures.int(parts[1])),
                        width: try XCTUnwrap(Fixtures.int(parts[2])),
                        height: try XCTUnwrap(Fixtures.int(parts[3]))
                    )
                }
                XCTAssertEqual(result.tiles, expectedTiles, label)
                XCTAssertEqual(
                    result.changedFraction,
                    try XCTUnwrap(Fixtures.number(expect["changed_fraction"])),
                    accuracy: 1e-12,
                    label
                )
                if result.keyframe { sawKeyframe = true }
                if !result.keyframe && !result.tiles.isEmpty { sawTiles = true }
                if !result.keyframe && result.tiles.isEmpty { sawQuiet = true }
            }
        }
        XCTAssertTrue(sawKeyframe)
        XCTAssertTrue(sawTiles)
        XCTAssertTrue(sawQuiet)
    }

    func testConfigDefaultsAndValidation() throws {
        let standard = TileConfig.standard
        XCTAssertEqual(standard.tileSize, 96)
        XCTAssertEqual(standard.threshold, 24)
        XCTAssertEqual(standard.keyframeFraction, 0.5)
        XCTAssertEqual(try TileConfig(tileSize: 96, threshold: 24, keyframeFraction: 0.5), standard)
        XCTAssertNoThrow(try TileConfig(tileSize: 4, threshold: 1, keyframeFraction: 1.0))
        XCTAssertNoThrow(try TileConfig(tileSize: 16, threshold: 765, keyframeFraction: 0.25))

        let bad: [(Int, Int, Double)] = [
            (3, 24, 0.5),
            (0, 24, 0.5),
            (16, 0, 0.5),
            (16, 766, 0.5),
            (16, 24, 0),
            (16, 24, 1.5),
            (16, 24, -0.1),
            (16, 24, .nan),
        ]
        for (tileSize, threshold, fraction) in bad {
            XCTAssertThrowsError(try TileConfig(tileSize: tileSize, threshold: threshold, keyframeFraction: fraction))
        }
    }

    func testFrameValidation() throws {
        let gate = FrameGate(config: try TileConfig(tileSize: 16))
        XCTAssertThrowsError(try gate.evaluate(width: 0, height: 10, data: [])) { error in
            XCTAssertEqual(error as? FrameError, .invalidWidth(0))
        }
        XCTAssertThrowsError(try gate.evaluate(width: 10, height: 0, data: [])) { error in
            XCTAssertEqual(error as? FrameError, .invalidHeight(0))
        }
        XCTAssertThrowsError(try gate.evaluate(width: 10, height: 10, data: [UInt8](repeating: 0, count: 400), bytesPerRow: 39)) { error in
            XCTAssertEqual(error as? FrameError, .bytesPerRowTooSmall(bytesPerRow: 39, minimum: 40))
        }
        XCTAssertThrowsError(try gate.evaluate(width: 10, height: 10, data: [UInt8](repeating: 0, count: 399))) { error in
            XCTAssertEqual(error as? FrameError, .bufferTooSmall(needed: 400, got: 399))
        }
    }

    func testFirstFrameIdenticalFrameResetAndResolutionChange() throws {
        let gate = FrameGate(config: try TileConfig(tileSize: 16))
        let frame = [UInt8](repeating: 0, count: 64 * 48 * 4)
        let first = try gate.evaluate(width: 64, height: 48, data: frame)
        XCTAssertEqual(first, GateResult(keyframe: true, tiles: [], changedFraction: 1.0))
        let second = try gate.evaluate(width: 64, height: 48, data: frame)
        XCTAssertEqual(second, GateResult(keyframe: false, tiles: [], changedFraction: 0.0))

        gate.reset()
        let afterReset = try gate.evaluate(width: 64, height: 48, data: frame)
        XCTAssertEqual(afterReset, GateResult(keyframe: true, tiles: [], changedFraction: 1.0))

        // 64x48 and 50x37 both give a 4x3 tile grid at tile size 16.
        let other = [UInt8](repeating: 0, count: 50 * 37 * 4)
        let resized = try gate.evaluate(width: 50, height: 37, data: other)
        XCTAssertEqual(resized, GateResult(keyframe: true, tiles: [], changedFraction: 1.0))
    }

    func testSignatureLayoutIsDeterministic() throws {
        // 8x8 frame, pixel BGRA = (10, 20, 30, 255), tile size 4 -> 2x2 tiles.
        var frame: [UInt8] = []
        frame.reserveCapacity(8 * 8 * 4)
        for _ in 0..<(8 * 8) {
            frame.append(contentsOf: [10, 20, 30, 255])
        }
        let signature: [UInt8] = try frame.withUnsafeBytes { raw in
            let base = try XCTUnwrap(raw.baseAddress)
            return try FrameGate.frameSignature(
                width: 8,
                height: 8,
                baseAddress: UnsafeRawPointer(base),
                tileSize: 4
            )
        }
        XCTAssertEqual(signature.count, 4 * 48)
        XCTAssertEqual(Array(signature[0..<3]), [30, 20, 10])  // R, G, B of first sub-block
        XCTAssertEqual(Array(signature[0..<48]), Array(signature[48..<96]))
    }
}
