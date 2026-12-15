import Foundation

/// Wire protocol v1 constants (shared with `server/src/nebulaone_server/protocol.py`).
public enum ProtocolLimits {
    public static let version = 1
    public static let maxLineBytes = 8 * 1024 * 1024
}

public enum WireDirection: String, Sendable, Equatable {
    case clientToServer = "c2s"
    case serverToClient = "s2c"
}

public enum ProtocolError: Error, Equatable, Sendable, CustomStringConvertible {
    case emptyMessage
    case invalidJSON(String)
    case notAnObject
    case missingType
    case unknownType(String)
    case wrongDirection(type: String, direction: WireDirection)
    case missingField(type: String, field: String)
    case wrongFieldType(type: String, field: String)
    case semantic(String)
    case lineTooLong(Int)

    public var description: String {
        switch self {
        case .emptyMessage:
            return "empty message"
        case .invalidJSON(let detail):
            return "invalid JSON: \(detail)"
        case .notAnObject:
            return "message must be a JSON object"
        case .missingType:
            return "message is missing a non-empty string field 'type'"
        case .unknownType(let type):
            return "unknown message type: '\(type)'"
        case .wrongDirection(let type, let direction):
            return "message type '\(type)' is not allowed in direction '\(direction.rawValue)'"
        case .missingField(let type, let field):
            return "\(type): missing required field '\(field)'"
        case .wrongFieldType(let type, let field):
            return "\(type): field '\(field)' has the wrong type"
        case .semantic(let message):
            return message
        case .lineTooLong(let limit):
            return "line exceeds \(limit) bytes"
        }
    }
}

// MARK: - Message payloads

public struct DisplayDescriptor: Sendable, Equatable {
    public var id: String
    public var boundsPt: [Double]
    public var scale: Double
    public var boundsPx: [Double]

    public init(id: String, boundsPt: [Double], scale: Double, boundsPx: [Double]) {
        self.id = id
        self.boundsPt = boundsPt
        self.scale = scale
        self.boundsPx = boundsPx
    }

    public func jsonObject() -> [String: Any] {
        [
            "id": id,
            "bounds_pt": boundsPt,
            "scale": scale,
            "bounds_px": boundsPx,
        ]
    }
}

public struct Hello: Sendable, Equatable {
    public var protoVer: Int
    public var clientId: String
    public var platform: String
    public var displays: [DisplayDescriptor]
    public var capabilities: [String: Bool]

    public init(
        protoVer: Int = ProtocolLimits.version,
        clientId: String,
        platform: String = "macos",
        displays: [DisplayDescriptor],
        capabilities: [String: Bool]
    ) {
        self.protoVer = protoVer
        self.clientId = clientId
        self.platform = platform
        self.displays = displays
        self.capabilities = capabilities
    }
}

public struct FrameMessage: Sendable, Equatable {
    public var ts: Double
    public var displayId: String
    public var keyframe: Bool?
    public var tiles: [[Double]]?
    public var imageBase64: String?

    public init(
        ts: Double,
        displayId: String,
        keyframe: Bool? = nil,
        tiles: [[Double]]? = nil,
        imageBase64: String? = nil
    ) {
        self.ts = ts
        self.displayId = displayId
        self.keyframe = keyframe
        self.tiles = tiles
        self.imageBase64 = imageBase64
    }
}

public struct AudioMessage: Sendable, Equatable {
    public var ts: Double
    public var pcmBase64: String
    public var sampleRate: Int

    public init(ts: Double, pcmBase64: String, sampleRate: Int) {
        self.ts = ts
        self.pcmBase64 = pcmBase64
        self.sampleRate = sampleRate
    }
}

public struct TextMessage: Sendable, Equatable {
    public var ts: Double
    public var text: String

    public init(ts: Double, text: String) {
        self.ts = ts
        self.text = text
    }
}

public struct UserTakeover: Sendable, Equatable {
    public var ts: Double

    public init(ts: Double) {
        self.ts = ts
    }
}

public struct ConfirmResponse: Sendable, Equatable {
    public var requestId: String
    public var allow: Bool

    public init(requestId: String, allow: Bool) {
        self.requestId = requestId
        self.allow = allow
    }
}

public struct Ping: Sendable, Equatable {
    public var ts: Double?

    public init(ts: Double? = nil) {
        self.ts = ts
    }
}

public struct StopMessage: Sendable, Equatable {
    public var reason: String?

    public init(reason: String? = nil) {
        self.reason = reason
    }
}

public struct Welcome: Sendable, Equatable {
    public var protoVer: Int
    public var sessionId: String
    public var serverManifest: JSONValue

    public init(protoVer: Int, sessionId: String, serverManifest: JSONValue) {
        self.protoVer = protoVer
        self.sessionId = sessionId
        self.serverManifest = serverManifest
    }
}

public struct ActionMessage: Sendable, Equatable {
    public var line: String
    public var seq: Int
    public var ts: Double?

    public init(line: String, seq: Int, ts: Double? = nil) {
        self.line = line
        self.seq = seq
        self.ts = ts
    }
}

public enum OverlayOp: String, Sendable, Equatable {
    case text
    case draw
    case clear
}

public struct OverlayMessage: Sendable, Equatable {
    public var op: OverlayOp
    public var payload: JSONValue?

    public init(op: OverlayOp, payload: JSONValue? = nil) {
        self.op = op
        self.payload = payload
    }
}

public struct ConfirmRequest: Sendable, Equatable {
    public var requestId: String
    public var verb: String
    public var description: String

    public init(requestId: String, verb: String, description: String) {
        self.requestId = requestId
        self.verb = verb
        self.description = description
    }
}

public enum StatusState: String, Sendable, Equatable {
    case idle
    case listening
    case acting
    case paused
    case stopped
}

public struct StatusMessage: Sendable, Equatable {
    public var state: StatusState
    public var model: String?
    public var usage: JSONValue?

    public init(state: StatusState, model: String? = nil, usage: JSONValue? = nil) {
        self.state = state
        self.model = model
        self.usage = usage
    }
}

public struct Pong: Sendable, Equatable {
    public var ts: Double?

    public init(ts: Double? = nil) {
        self.ts = ts
    }
}

public struct ErrorInfo: Sendable, Equatable {
    public var code: String
    public var message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }
}

// MARK: - Client -> server messages

public enum ClientMessage: Sendable, Equatable {
    case hello(Hello)
    case frame(FrameMessage)
    case audioUL(AudioMessage)
    case text(TextMessage)
    case userTakeover(UserTakeover)
    case confirmResponse(ConfirmResponse)
    case ping(Ping)
    case stop(StopMessage)

    public static let validTypes: Set<String> = [
        "hello", "frame", "audio_ul", "text", "user_takeover", "confirm_response", "ping", "stop",
    ]

    public static func decode(line: String) throws -> ClientMessage {
        try decode(object: WireJSON.parseLine(line))
    }

    public static func decode(line: Data) throws -> ClientMessage {
        try decode(line: WireJSON.utf8String(from: line))
    }

    static func decode(object: [String: Any]) throws -> ClientMessage {
        let type = try WireJSON.messageType(object)
        switch type {
        case "hello":
            return .hello(try decodeHello(object))
        case "frame":
            return .frame(try decodeFrameMessage(object))
        case "audio_ul":
            return .audioUL(try decodeAudio(object, type: "audio_ul"))
        case "text":
            let ts = try WireJSON.requireDouble(object, "ts", .number, "text")
            let text = try WireJSON.requireString(object, "text", .string, "text")
            return .text(TextMessage(ts: ts, text: text))
        case "user_takeover":
            let ts = try WireJSON.requireDouble(object, "ts", .number, "user_takeover")
            return .userTakeover(UserTakeover(ts: ts))
        case "confirm_response":
            let requestId = try WireJSON.requireString(object, "request_id", .string, "confirm_response")
            let allow = try WireJSON.requireBool(object, "allow", .bool, "confirm_response")
            return .confirmResponse(ConfirmResponse(requestId: requestId, allow: allow))
        case "ping":
            let ts = try WireJSON.optionalDouble(object, "ts", .number, "ping")
            return .ping(Ping(ts: ts))
        case "stop":
            let reason = try WireJSON.optionalString(object, "reason", .string, "stop")
            return .stop(StopMessage(reason: reason))
        default:
            if ServerMessage.validTypes.contains(type) {
                throw ProtocolError.wrongDirection(type: type, direction: .clientToServer)
            }
            throw ProtocolError.unknownType(type)
        }
    }

    public func jsonObject() -> [String: Any] {
        switch self {
        case .hello(let message):
            var object: [String: Any] = [
                "type": "hello",
                "proto_ver": message.protoVer,
                "client_id": message.clientId,
                "platform": message.platform,
                "displays": message.displays.map { $0.jsonObject() },
                "capabilities": message.capabilities,
            ]
            object["type"] = "hello"
            return object
        case .frame(let message):
            var object: [String: Any] = [
                "type": "frame",
                "ts": message.ts,
                "display_id": message.displayId,
            ]
            if let keyframe = message.keyframe { object["keyframe"] = keyframe }
            if let tiles = message.tiles { object["tiles"] = tiles }
            if let image = message.imageBase64 { object["image_b64"] = image }
            return object
        case .audioUL(let message):
            return [
                "type": "audio_ul",
                "ts": message.ts,
                "pcm_b64": message.pcmBase64,
                "sample_rate": message.sampleRate,
            ]
        case .text(let message):
            return ["type": "text", "ts": message.ts, "text": message.text]
        case .userTakeover(let message):
            return ["type": "user_takeover", "ts": message.ts]
        case .confirmResponse(let message):
            return ["type": "confirm_response", "request_id": message.requestId, "allow": message.allow]
        case .ping(let message):
            var object: [String: Any] = ["type": "ping"]
            if let ts = message.ts { object["ts"] = ts }
            return object
        case .stop(let message):
            var object: [String: Any] = ["type": "stop"]
            if let reason = message.reason { object["reason"] = reason }
            return object
        }
    }

    /// Compact single-line JSON with a trailing newline (NDJSON frame).
    public func jsonLine() throws -> Data {
        try WireJSON.serialize(jsonObject())
    }

    /// Compact single-line JSON without the trailing newline.
    public func jsonString() throws -> String {
        try WireJSON.utf8String(from: jsonLine()).trimmingCharacters(in: .newlines)
    }
}

// MARK: - Server -> client messages

public enum ServerMessage: Sendable, Equatable {
    case welcome(Welcome)
    case action(ActionMessage)
    case overlay(OverlayMessage)
    case audioDL(AudioMessage)
    case confirmRequest(ConfirmRequest)
    case status(StatusMessage)
    case stop(StopMessage)
    case pong(Pong)
    case error(ErrorInfo)

    public static let validTypes: Set<String> = [
        "welcome", "action", "overlay", "audio_dl", "confirm_request", "status", "stop", "pong", "error",
    ]

    public static let allTypes: Set<String> = ClientMessage.validTypes.union(validTypes)

    public static func decode(line: String) throws -> ServerMessage {
        try decode(object: WireJSON.parseLine(line))
    }

    public static func decode(line: Data) throws -> ServerMessage {
        try decode(line: WireJSON.utf8String(from: line))
    }

    static func decode(object: [String: Any]) throws -> ServerMessage {
        let type = try WireJSON.messageType(object)
        switch type {
        case "welcome":
            let protoVer = try WireJSON.requireInt(object, "proto_ver", .integer, "welcome")
            guard protoVer >= 1 else { throw ProtocolError.semantic("welcome: proto_ver must be >= 1") }
            let sessionId = try WireJSON.requireString(object, "session_id", .string, "welcome")
            guard !sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw ProtocolError.semantic("welcome: session_id must be non-empty")
            }
            let manifestValue = try WireJSON.require(object, "server_manifest", .object, "welcome")
            guard let manifest = manifestValue as? [String: Any] else {
                throw ProtocolError.wrongFieldType(type: "welcome", field: "server_manifest")
            }
            guard manifest["actor"] is [String: Any] else {
                throw ProtocolError.semantic("welcome: server_manifest.actor must be an object")
            }
            guard manifest["roles"] is [String: Any] else {
                throw ProtocolError.semantic("welcome: server_manifest.roles must be an object")
            }
            return .welcome(Welcome(protoVer: protoVer, sessionId: sessionId, serverManifest: try JSONValue(any: manifest)))
        case "action":
            let line = try WireJSON.requireString(object, "line", .string, "action")
            guard !line.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw ProtocolError.semantic("action: line must be non-empty")
            }
            let seq = try WireJSON.requireInt(object, "seq", .integer, "action")
            guard seq >= 1 else { throw ProtocolError.semantic("action: seq must be >= 1") }
            let ts = try WireJSON.optionalDouble(object, "ts", .number, "action")
            return .action(ActionMessage(line: line, seq: seq, ts: ts))
        case "overlay":
            let opValue = try WireJSON.requireString(object, "op", .string, "overlay")
            guard let op = OverlayOp(rawValue: opValue) else {
                throw ProtocolError.semantic("overlay: op must be one of ['clear', 'draw', 'text']")
            }
            var payload: JSONValue?
            if let raw = try WireJSON.optional(object, "payload", .object, "overlay") {
                payload = try JSONValue(any: raw)
            }
            return .overlay(OverlayMessage(op: op, payload: payload))
        case "audio_dl":
            return .audioDL(try decodeAudio(object, type: "audio_dl"))
        case "confirm_request":
            let requestId = try WireJSON.requireString(object, "request_id", .string, "confirm_request")
            let verb = try WireJSON.requireString(object, "verb", .string, "confirm_request")
            let description = try WireJSON.requireString(object, "description", .string, "confirm_request")
            return .confirmRequest(ConfirmRequest(requestId: requestId, verb: verb, description: description))
        case "status":
            let stateValue = try WireJSON.requireString(object, "state", .string, "status")
            guard let state = StatusState(rawValue: stateValue) else {
                throw ProtocolError.semantic("status: state must be one of ['acting', 'idle', 'listening', 'paused', 'stopped']")
            }
            let model = try WireJSON.optionalString(object, "model", .string, "status")
            var usage: JSONValue?
            if let raw = try WireJSON.optional(object, "usage", .object, "status") {
                usage = try JSONValue(any: raw)
            }
            return .status(StatusMessage(state: state, model: model, usage: usage))
        case "stop":
            let reason = try WireJSON.optionalString(object, "reason", .string, "stop")
            return .stop(StopMessage(reason: reason))
        case "pong":
            let ts = try WireJSON.optionalDouble(object, "ts", .number, "pong")
            return .pong(Pong(ts: ts))
        case "error":
            let code = try WireJSON.requireString(object, "code", .string, "error")
            guard !code.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw ProtocolError.semantic("error: code must be non-empty")
            }
            let message = try WireJSON.requireString(object, "message", .string, "error")
            guard !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw ProtocolError.semantic("error: message must be non-empty")
            }
            return .error(ErrorInfo(code: code, message: message))
        default:
            if ClientMessage.validTypes.contains(type) {
                throw ProtocolError.wrongDirection(type: type, direction: .serverToClient)
            }
            throw ProtocolError.unknownType(type)
        }
    }

    public func jsonObject() -> [String: Any] {
        switch self {
        case .welcome(let message):
            return [
                "type": "welcome",
                "proto_ver": message.protoVer,
                "session_id": message.sessionId,
                "server_manifest": message.serverManifest.anyValue,
            ]
        case .action(let message):
            var object: [String: Any] = ["type": "action", "line": message.line, "seq": message.seq]
            if let ts = message.ts { object["ts"] = ts }
            return object
        case .overlay(let message):
            var object: [String: Any] = ["type": "overlay", "op": message.op.rawValue]
            if let payload = message.payload { object["payload"] = payload.anyValue }
            return object
        case .audioDL(let message):
            return [
                "type": "audio_dl",
                "ts": message.ts,
                "pcm_b64": message.pcmBase64,
                "sample_rate": message.sampleRate,
            ]
        case .confirmRequest(let message):
            return [
                "type": "confirm_request",
                "request_id": message.requestId,
                "verb": message.verb,
                "description": message.description,
            ]
        case .status(let message):
            var object: [String: Any] = ["type": "status", "state": message.state.rawValue]
            if let model = message.model { object["model"] = model }
            if let usage = message.usage { object["usage"] = usage.anyValue }
            return object
        case .stop(let message):
            var object: [String: Any] = ["type": "stop"]
            if let reason = message.reason { object["reason"] = reason }
            return object
        case .pong(let message):
            var object: [String: Any] = ["type": "pong"]
            if let ts = message.ts { object["ts"] = ts }
            return object
        case .error(let message):
            return ["type": "error", "code": message.code, "message": message.message]
        }
    }

    /// Compact single-line JSON with a trailing newline (NDJSON frame).
    public func jsonLine() throws -> Data {
        try WireJSON.serialize(jsonObject())
    }

    /// Compact single-line JSON without the trailing newline.
    public func jsonString() throws -> String {
        try WireJSON.utf8String(from: jsonLine()).trimmingCharacters(in: .newlines)
    }
}

// MARK: - Shared field decoding

enum JSONFieldType {
    case integer
    case number
    case string
    case bool
    case list
    case object
}

enum WireJSON {
    static func utf8String(from data: Data) throws -> String {
        if data.count > ProtocolLimits.maxLineBytes {
            throw ProtocolError.lineTooLong(ProtocolLimits.maxLineBytes)
        }
        guard let text = String(data: data, encoding: .utf8) else {
            throw ProtocolError.invalidJSON("message is not valid UTF-8")
        }
        return text
    }

    static func parseLine(_ line: String) throws -> [String: Any] {
        if line.utf8.count > ProtocolLimits.maxLineBytes {
            throw ProtocolError.lineTooLong(ProtocolLimits.maxLineBytes)
        }
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            throw ProtocolError.emptyMessage
        }
        let parsed: Any
        do {
            parsed = try JSONSerialization.jsonObject(with: Data(trimmed.utf8), options: [])
        } catch {
            throw ProtocolError.invalidJSON("malformed JSON")
        }
        guard let object = parsed as? [String: Any] else {
            throw ProtocolError.notAnObject
        }
        return object
    }

    static func serialize(_ object: [String: Any]) throws -> Data {
        let data: Data
        do {
            data = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        } catch {
            throw ProtocolError.invalidJSON("message is not JSON-serializable")
        }
        if data.count + 1 > ProtocolLimits.maxLineBytes {
            throw ProtocolError.semantic("message exceeds \(ProtocolLimits.maxLineBytes) bytes")
        }
        var out = data
        out.append(0x0A)
        return out
    }

    static func messageType(_ object: [String: Any]) throws -> String {
        guard let raw = object["type"] else { throw ProtocolError.missingType }
        guard let type = raw as? String else { throw ProtocolError.missingType }
        guard !type.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw ProtocolError.missingType
        }
        return type
    }

    static func matches(_ value: Any, _ expected: JSONFieldType) -> Bool {
        guard let kind = JSONValue.type(of: value) else { return false }
        switch expected {
        case .integer:
            return kind == .integer
        case .number:
            return kind == .integer || kind == .floating
        case .string:
            return kind == .string
        case .bool:
            return kind == .boolean
        case .list:
            return kind == .array
        case .object:
            return kind == .object
        }
    }

    static func doubleValue(_ value: Any) -> Double {
        if let number = value as? NSNumber { return number.doubleValue }
        if let value = value as? Double { return value }
        if let value = value as? Int { return Double(value) }
        return 0
    }

    static func intValue(_ value: Any) -> Int {
        if let value = value as? Int { return value }
        if let number = value as? NSNumber { return number.intValue }
        return 0
    }

    static func require(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Any {
        guard let value = object[field] else {
            throw ProtocolError.missingField(type: messageType, field: field)
        }
        guard matches(value, type) else {
            throw ProtocolError.wrongFieldType(type: messageType, field: field)
        }
        return value
    }

    static func optional(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Any? {
        guard let value = object[field] else { return nil }
        guard matches(value, type) else {
            throw ProtocolError.wrongFieldType(type: messageType, field: field)
        }
        return value
    }

    static func requireInt(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Int {
        intValue(try require(object, field, type, messageType))
    }

    static func requireDouble(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Double {
        doubleValue(try require(object, field, type, messageType))
    }

    static func requireString(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> String {
        guard let value = try require(object, field, type, messageType) as? String else {
            throw ProtocolError.wrongFieldType(type: messageType, field: field)
        }
        return value
    }

    static func requireBool(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Bool {
        guard let value = try require(object, field, type, messageType) as? NSNumber else {
            throw ProtocolError.wrongFieldType(type: messageType, field: field)
        }
        return value.boolValue
    }

    static func optionalDouble(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Double? {
        guard let value = try optional(object, field, type, messageType) else { return nil }
        return doubleValue(value)
    }

    static func optionalString(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> String? {
        guard let value = try optional(object, field, type, messageType) else { return nil }
        guard let text = value as? String else {
            throw ProtocolError.wrongFieldType(type: messageType, field: field)
        }
        return text
    }

    static func optionalBool(_ object: [String: Any], _ field: String, _ type: JSONFieldType, _ messageType: String) throws -> Bool? {
        guard let value = try optional(object, field, type, messageType) else { return nil }
        guard let number = value as? NSNumber else {
            throw ProtocolError.wrongFieldType(type: messageType, field: field)
        }
        return number.boolValue
    }
}

// MARK: - Message-specific decoders

private func decodeHello(_ object: [String: Any]) throws -> Hello {
    let protoVer = try WireJSON.requireInt(object, "proto_ver", .integer, "hello")
    guard protoVer >= 1 else { throw ProtocolError.semantic("hello: proto_ver must be >= 1") }
    let clientId = try WireJSON.requireString(object, "client_id", .string, "hello")
    guard !clientId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        throw ProtocolError.semantic("hello: client_id must be non-empty")
    }
    let platform = try WireJSON.requireString(object, "platform", .string, "hello")
    guard !platform.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        throw ProtocolError.semantic("hello: platform must be non-empty")
    }
    let displaysValue = try WireJSON.require(object, "displays", .list, "hello")
    guard let displayList = displaysValue as? [Any], !displayList.isEmpty else {
        throw ProtocolError.semantic("hello: displays must contain at least one display")
    }
    var displays: [DisplayDescriptor] = []
    for item in displayList {
        displays.append(try decodeDisplayDescriptor(item))
    }
    let capabilitiesValue = try WireJSON.require(object, "capabilities", .object, "hello")
    guard let capabilityDict = capabilitiesValue as? [String: Any] else {
        throw ProtocolError.wrongFieldType(type: "hello", field: "capabilities")
    }
    var capabilities: [String: Bool] = [:]
    for (key, value) in capabilityDict {
        guard JSONValue.type(of: value) == .boolean else {
            throw ProtocolError.semantic("hello: capabilities must map strings to booleans")
        }
        capabilities[key] = (value as? NSNumber)?.boolValue ?? ((value as? Bool) ?? false)
    }
    return Hello(
        protoVer: protoVer,
        clientId: clientId,
        platform: platform,
        displays: displays,
        capabilities: capabilities
    )
}

private func decodeDisplayDescriptor(_ item: Any) throws -> DisplayDescriptor {
    guard let dict = item as? [String: Any] else {
        throw ProtocolError.semantic("hello: display must be an object")
    }
    guard let rawId = dict["id"], let displayId = rawId as? String,
          !displayId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        throw ProtocolError.semantic("hello: display.id must be a non-empty string")
    }
    let boundsPt = try decodeRect(dict["bounds_pt"], where: "hello: display.bounds_pt")
    let boundsPx = try decodeRect(dict["bounds_px"], where: "hello: display.bounds_px")
    guard let rawScale = dict["scale"], WireJSON.matches(rawScale, .number) else {
        throw ProtocolError.semantic("hello: display.scale must be a positive number")
    }
    let scale = WireJSON.doubleValue(rawScale)
    guard scale > 0 else {
        throw ProtocolError.semantic("hello: display.scale must be a positive number")
    }
    return DisplayDescriptor(id: displayId, boundsPt: boundsPt, scale: scale, boundsPx: boundsPx)
}

private func decodeRect(_ value: Any?, where location: String) throws -> [Double] {
    guard let value, let items = value as? [Any], items.count == 4 else {
        throw ProtocolError.semantic("\(location) must be a list of 4 numbers")
    }
    var out: [Double] = []
    for item in items {
        guard WireJSON.matches(item, .number) else {
            throw ProtocolError.semantic("\(location) must be a list of 4 numbers")
        }
        out.append(WireJSON.doubleValue(item))
    }
    return out
}

private func decodeFrameMessage(_ object: [String: Any]) throws -> FrameMessage {
    let ts = try WireJSON.requireDouble(object, "ts", .number, "frame")
    let displayId = try WireJSON.requireString(object, "display_id", .string, "frame")
    guard !displayId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        throw ProtocolError.semantic("frame: display_id must be non-empty")
    }
    let keyframe = try WireJSON.optionalBool(object, "keyframe", .bool, "frame")
    var tiles: [[Double]]?
    if let tilesValue = try WireJSON.optional(object, "tiles", .list, "frame") {
        guard let tileList = tilesValue as? [Any] else {
            throw ProtocolError.wrongFieldType(type: "frame", field: "tiles")
        }
        var out: [[Double]] = []
        for tile in tileList {
            out.append(try decodeRect(tile, where: "frame: each tile"))
        }
        tiles = out
    }
    let image = try WireJSON.optionalString(object, "image_b64", .string, "frame")
    return FrameMessage(ts: ts, displayId: displayId, keyframe: keyframe, tiles: tiles, imageBase64: image)
}

private func decodeAudio(_ object: [String: Any], type: String) throws -> AudioMessage {
    let ts = try WireJSON.requireDouble(object, "ts", .number, type)
    let pcm = try WireJSON.requireString(object, "pcm_b64", .string, type)
    let sampleRate = try WireJSON.requireInt(object, "sample_rate", .integer, type)
    guard sampleRate > 0 else {
        throw ProtocolError.semantic("\(type): sample_rate must be > 0")
    }
    return AudioMessage(ts: ts, pcmBase64: pcm, sampleRate: sampleRate)
}
