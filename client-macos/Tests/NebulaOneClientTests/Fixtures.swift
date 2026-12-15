import Foundation
import XCTest
@testable import NebulaOneClient

/// Access to the shared cross-language fixtures at `<repo>/fixtures/`.
///
/// Path is resolved from `#filePath`:
/// `<repo>/client-macos/Tests/NebulaOneClientTests/Fixtures.swift` -> up 4 -> `<repo>`.
enum Fixtures {
    static let root: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()

    static func data(_ relativePath: String) throws -> Data {
        try Data(contentsOf: root.appendingPathComponent(relativePath))
    }

    static func json(_ relativePath: String) throws -> Any {
        try JSONSerialization.jsonObject(with: data(relativePath), options: [])
    }

    /// Parse a compact JSON line into a JSONValue.
    static func value(fromJSONLine line: String) throws -> JSONValue {
        let parsed = try JSONSerialization.jsonObject(with: Data(line.utf8), options: [])
        return try JSONValue(any: parsed)
    }

    /// Serialize a JSON-compatible object and parse it back into a JSONValue so
    /// both sides are classified identically (numbers, booleans).
    static func value(fromJSONObject object: [String: Any]) throws -> JSONValue {
        let encoded = try JSONSerialization.data(withJSONObject: object, options: [])
        let parsed = try JSONSerialization.jsonObject(with: encoded, options: [])
        return try JSONValue(any: parsed)
    }

    static func number(_ value: Any?) -> Double? {
        guard let value, let number = value as? NSNumber else { return nil }
        return number.doubleValue
    }

    static func int(_ value: Any?) -> Int? {
        guard let value, let number = value as? NSNumber else { return nil }
        return number.intValue
    }
}
