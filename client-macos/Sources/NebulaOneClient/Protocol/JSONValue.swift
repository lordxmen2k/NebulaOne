import Foundation

/// JSON value tree used for free-form protocol fields (manifest, payload, usage)
/// that need to stay `Sendable` and `Equatable`.
public enum JSONType: Sendable, Equatable {
    case null
    case boolean
    case integer
    case floating
    case string
    case array
    case object
}

public enum JSONValue: Sendable, Equatable {
    case null
    case bool(Bool)
    case number(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    /// Classify a value produced by `JSONSerialization` (or a plain JSON-compatible value).
    ///
    /// Booleans are recognized before numbers: JSON booleans are `NSNumber` with the
    /// `c`/`B` objC type on Darwin, while JSON integers report `i`/`q`/`l` and
    /// doubles report `d`.
    public static func type(of value: Any) -> JSONType? {
        if value is NSNull { return .null }
        if value is String { return .string }
        if let number = value as? NSNumber {
            let objCType = String(cString: number.objCType)
            if objCType == "d" || objCType == "f" { return .floating }
            if objCType == "c" || objCType == "C" || objCType == "B" { return .boolean }
            return .integer
        }
        if value is Bool { return .boolean }
        if value is [Any] { return .array }
        if value is [String: Any] { return .object }
        return nil
    }

    /// Convert a value produced by `JSONSerialization` into a `JSONValue`.
    public init(any value: Any) throws {
        guard let kind = JSONValue.type(of: value) else {
            throw ProtocolError.invalidJSON("unsupported JSON value")
        }
        switch kind {
        case .null:
            self = .null
        case .boolean:
            if let number = value as? NSNumber {
                self = .bool(number.boolValue)
            } else {
                self = .bool((value as? Bool) ?? false)
            }
        case .integer, .floating:
            self = .number((value as? NSNumber)?.doubleValue ?? 0)
        case .string:
            self = .string((value as? String) ?? "")
        case .array:
            let items = (value as? [Any]) ?? []
            self = .array(try items.map { try JSONValue(any: $0) })
        case .object:
            let dict = (value as? [String: Any]) ?? [:]
            var object: [String: JSONValue] = [:]
            for (key, item) in dict {
                object[key] = try JSONValue(any: item)
            }
            self = .object(object)
        }
    }

    /// Convert back to a JSONSerialization-compatible object tree.
    public var anyValue: Any {
        switch self {
        case .null:
            return NSNull()
        case .bool(let flag):
            return flag
        case .number(let number):
            return number
        case .string(let text):
            return text
        case .array(let items):
            return items.map { $0.anyValue }
        case .object(let dict):
            var out: [String: Any] = [:]
            for (key, item) in dict {
                out[key] = item.anyValue
            }
            return out
        }
    }

    public var objectValue: [String: JSONValue]? {
        if case .object(let dict) = self { return dict }
        return nil
    }
}
