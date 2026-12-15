import XCTest
@testable import NebulaOneClient

final class DisplayGeometryTests: XCTestCase {
    private func loadFixture() throws -> [String: Any] {
        try XCTUnwrap(try Fixtures.json("fixtures/display_cases.json") as? [String: Any])
    }

    private func loadLayouts(_ root: [String: Any]) throws -> [String: [DisplayInfo]] {
        let rawLayouts = try XCTUnwrap(root["layouts"] as? [[String: Any]])
        var layouts: [String: [DisplayInfo]] = [:]
        for layout in rawLayouts {
            let name = try XCTUnwrap(layout["name"] as? String)
            let entries = try XCTUnwrap(layout["displays"] as? [[String: Any]])
            var displays: [DisplayInfo] = []
            for entry in entries {
                let bounds = try XCTUnwrap(entry["bounds_pt"] as? [Any])
                XCTAssertEqual(bounds.count, 4, "layout \(name)")
                let info = try DisplayInfo(
                    id: try XCTUnwrap(entry["id"] as? String),
                    boundsPt: RectD(
                        x: try XCTUnwrap(Fixtures.number(bounds[0])),
                        y: try XCTUnwrap(Fixtures.number(bounds[1])),
                        width: try XCTUnwrap(Fixtures.number(bounds[2])),
                        height: try XCTUnwrap(Fixtures.number(bounds[3]))
                    ),
                    scale: try XCTUnwrap(Fixtures.number(entry["scale"]))
                )
                displays.append(info)
            }
            layouts[name] = displays
        }
        return layouts
    }

    func testDescriptorsMatchFixtures() throws {
        let root = try loadFixture()
        let rawLayouts = try XCTUnwrap(root["layouts"] as? [[String: Any]])
        let layouts = try loadLayouts(root)
        for layout in rawLayouts {
            let name = try XCTUnwrap(layout["name"] as? String)
            let entries = try XCTUnwrap(layout["displays"] as? [[String: Any]])
            let displays = try XCTUnwrap(layouts[name])
            for (entry, display) in zip(entries, displays) {
                let expected = try Fixtures.value(fromJSONObject: entry)
                let actual = try Fixtures.value(fromJSONObject: display.descriptor.jsonObject())
                XCTAssertEqual(actual, expected, "layout \(name) display \(display.id)")
            }
        }
    }

    func testMappingsMatchFixtures() throws {
        let root = try loadFixture()
        let layouts = try loadLayouts(root)
        let mappings = try XCTUnwrap(root["mappings"] as? [[String: Any]])
        XCTAssertGreaterThan(mappings.count, 20)
        for item in mappings {
            let layout = try XCTUnwrap(item["layout"] as? String)
            let displayId = try XCTUnwrap(item["display"] as? String)
            let display = try XCTUnwrap(try XCTUnwrap(layouts[layout]).first { $0.id == displayId })
            let nx = try XCTUnwrap(Fixtures.int(item["nx"]))
            let ny = try XCTUnwrap(Fixtures.int(item["ny"]))
            let expectedLocal = try XCTUnwrap(item["local_px"] as? [Any])
            let expectedPoint = try XCTUnwrap(item["global_pt"] as? [Any])
            let local = try DisplayGeometry.localPixel(display: display, nx: nx, ny: ny)
            XCTAssertEqual(local.x, try XCTUnwrap(Fixtures.int(expectedLocal[0])), "\(layout) \(displayId) \(nx),\(ny)")
            XCTAssertEqual(local.y, try XCTUnwrap(Fixtures.int(expectedLocal[1])), "\(layout) \(displayId) \(nx),\(ny)")
            let point = try DisplayGeometry.globalPoint(display: display, nx: nx, ny: ny)
            XCTAssertEqual(point.x, try XCTUnwrap(Fixtures.number(expectedPoint[0])), accuracy: 1e-9, "\(layout) \(displayId) \(nx),\(ny)")
            XCTAssertEqual(point.y, try XCTUnwrap(Fixtures.number(expectedPoint[1])), accuracy: 1e-9, "\(layout) \(displayId) \(nx),\(ny)")
        }
    }

    func testRoundtripsMatchFixtures() throws {
        let root = try loadFixture()
        let layouts = try loadLayouts(root)
        let roundtrips = try XCTUnwrap(root["roundtrips"] as? [[String: Any]])
        XCTAssertGreaterThan(roundtrips.count, 10)
        for item in roundtrips {
            let layout = try XCTUnwrap(item["layout"] as? String)
            let displayId = try XCTUnwrap(item["display"] as? String)
            let display = try XCTUnwrap(try XCTUnwrap(layouts[layout]).first { $0.id == displayId })
            let local = try XCTUnwrap(item["local_px"] as? [Any])
            let expected = try XCTUnwrap(item["norm"] as? [Any])
            let normalized = DisplayGeometry.normalized(
                display: display,
                localPixelX: try XCTUnwrap(Fixtures.int(local[0])),
                localPixelY: try XCTUnwrap(Fixtures.int(local[1]))
            )
            XCTAssertEqual(normalized.nx, try XCTUnwrap(Fixtures.int(expected[0])), "\(layout) \(displayId)")
            XCTAssertEqual(normalized.ny, try XCTUnwrap(Fixtures.int(expected[1])), "\(layout) \(displayId)")
        }
    }

    func testDisplayHitsMatchFixtures() throws {
        let root = try loadFixture()
        let layouts = try loadLayouts(root)
        let hits = try XCTUnwrap(root["display_hits"] as? [[String: Any]])
        XCTAssertGreaterThan(hits.count, 10)
        for item in hits {
            let layout = try XCTUnwrap(item["layout"] as? String)
            let displays = try XCTUnwrap(layouts[layout])
            let point = try XCTUnwrap(item["point_pt"] as? [Any])
            let expected = item["display"] as? String
            let found = DisplayGeometry.display(
                atPoint: PointD(
                    x: try XCTUnwrap(Fixtures.number(point[0])),
                    y: try XCTUnwrap(Fixtures.number(point[1]))
                ),
                in: displays
            )?.id
            XCTAssertEqual(found, expected, "\(layout) \(point)")
        }
    }

    func testInvalidDisplaysAreRejected() {
        let valid = RectD(x: 0, y: 0, width: 100, height: 100)
        XCTAssertThrowsError(try DisplayInfo(id: "", boundsPt: valid, scale: 1))
        XCTAssertThrowsError(try DisplayInfo(id: "   ", boundsPt: valid, scale: 1))
        XCTAssertThrowsError(try DisplayInfo(id: "main", boundsPt: RectD(x: 0, y: 0, width: 0, height: 100), scale: 1))
        XCTAssertThrowsError(try DisplayInfo(id: "main", boundsPt: RectD(x: 0, y: 0, width: 100, height: -1), scale: 1))
        XCTAssertThrowsError(try DisplayInfo(id: "main", boundsPt: valid, scale: 0))
        XCTAssertThrowsError(try DisplayInfo(id: "main", boundsPt: valid, scale: -2))
        XCTAssertThrowsError(try DisplayInfo(id: "main", boundsPt: valid, scale: .nan))
        XCTAssertThrowsError(try DisplayInfo(id: "main", boundsPt: RectD(x: 0, y: 0, width: .infinity, height: 100), scale: 1))
    }

    func testNormalizedBoundsAreEnforced() throws {
        let display = try DisplayInfo(id: "main", boundsPt: RectD(x: 0, y: 0, width: 1440, height: 900), scale: 1)
        XCTAssertNoThrow(try DisplayGeometry.localPixel(display: display, nx: 0, ny: 0))
        XCTAssertNoThrow(try DisplayGeometry.localPixel(display: display, nx: 1000, ny: 1000))
        XCTAssertThrowsError(try DisplayGeometry.localPixel(display: display, nx: -1, ny: 0)) { error in
            XCTAssertEqual(error as? GeometryError, .normalizedOutOfRange(nx: -1, ny: 0))
        }
        XCTAssertThrowsError(try DisplayGeometry.localPixel(display: display, nx: 0, ny: 1001))
        XCTAssertThrowsError(try DisplayGeometry.globalPoint(display: display, nx: 1001, ny: 0))
    }

    func testHalfToEvenRoundingAtTies() throws {
        let ties = try DisplayInfo(id: "ties", boundsPt: RectD(x: 0, y: 0, width: 501, height: 501), scale: 1)
        let expected: [(Int, Int)] = [(1, 0), (3, 2), (5, 2), (7, 4), (9, 4)]
        for (nx, expectedPx) in expected {
            let point = try DisplayGeometry.localPixel(display: ties, nx: nx, ny: nx)
            XCTAssertEqual(point.x, expectedPx, "nx \(nx)")
            XCTAssertEqual(point.y, expectedPx, "nx \(nx)")
        }
    }

    func testDescriptorProducesAValidHello() throws {
        let display = try DisplayInfo(
            id: "main",
            boundsPt: RectD(x: 0, y: 0, width: 1512, height: 982),
            scale: 2
        )
        XCTAssertEqual(display.boundsPx, PixelRect(x: 0, y: 0, width: 3024, height: 1964))
        let message = ClientMessage.hello(Hello(
            clientId: "mac-client-1",
            displays: [display.descriptor],
            capabilities: ["screen": true, "input": true]
        ))
        let decoded = try ClientMessage.decode(line: try message.jsonString())
        XCTAssertEqual(decoded, message)
    }
}
