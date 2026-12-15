import XCTest
@testable import NebulaOneClient

final class ProtocolFixtureTests: XCTestCase {
    private struct Case {
        let name: String
        let direction: String
        let line: String
        let valid: Bool
    }

    private func loadCases() throws -> [Case] {
        let root = try XCTUnwrap(try Fixtures.json("fixtures/protocol_v1.json") as? [String: Any])
        XCTAssertEqual(Fixtures.int(root["protocol"]), 1)
        let rawCases = try XCTUnwrap(root["cases"] as? [[String: Any]])
        return try rawCases.map { item in
            Case(
                name: try XCTUnwrap(item["name"] as? String),
                direction: try XCTUnwrap(item["direction"] as? String),
                line: try XCTUnwrap(item["line"] as? String),
                valid: try XCTUnwrap(item["valid"] as? Bool)
            )
        }
    }

    private func reencode(direction: String, line: String) throws -> String {
        switch direction {
        case "c2s":
            return try ClientMessage.decode(line: line).jsonString()
        case "s2c":
            return try ServerMessage.decode(line: line).jsonString()
        default:
            XCTFail("unknown direction '\(direction)'")
            return ""
        }
    }

    func testValidCasesDecodeAndReencode() throws {
        var count = 0
        for item in try loadCases() where item.valid {
            count += 1
            let original = try Fixtures.value(fromJSONLine: item.line)
            let encoded = try reencode(direction: item.direction, line: item.line)
            let reencoded = try Fixtures.value(fromJSONLine: encoded)
            XCTAssertEqual(reencoded, original, "case \(item.name)")
        }
        XCTAssertGreaterThan(count, 20)
    }

    func testInvalidCasesAreRejected() throws {
        var count = 0
        for item in try loadCases() where !item.valid {
            count += 1
            XCTAssertThrowsError(
                try reencode(direction: item.direction, line: item.line),
                "case \(item.name) should be rejected"
            )
        }
        XCTAssertGreaterThan(count, 20)
    }

    func testValidCasesCoverEveryMessageType() throws {
        var seen: Set<String> = []
        for item in try loadCases() where item.valid {
            let object = try XCTUnwrap(
                JSONSerialization.jsonObject(with: Data(item.line.utf8)) as? [String: Any]
            )
            if let type = object["type"] as? String {
                seen.insert(type)
            }
        }
        XCTAssertEqual(seen, ServerMessage.allTypes)
    }
}

final class JSONValueTests: XCTestCase {
    func testJSONSerializationTypesAreClassified() throws {
        let line = #"{"b":true,"f":false,"i":1,"z":0,"neg":-7,"d":1.5,"e":1.0,"s":"x","n":null,"a":[1,true],"o":{"k":1}}"#
        let parsed = try XCTUnwrap(
            JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any]
        )
        XCTAssertEqual(JSONValue.type(of: parsed["b"]!), .boolean)
        XCTAssertEqual(JSONValue.type(of: parsed["f"]!), .boolean)
        XCTAssertEqual(JSONValue.type(of: parsed["i"]!), .integer)
        XCTAssertEqual(JSONValue.type(of: parsed["z"]!), .integer)
        XCTAssertEqual(JSONValue.type(of: parsed["neg"]!), .integer)
        XCTAssertEqual(JSONValue.type(of: parsed["d"]!), .floating)
        XCTAssertEqual(JSONValue.type(of: parsed["e"]!), .floating)
        XCTAssertEqual(JSONValue.type(of: parsed["s"]!), .string)
        XCTAssertEqual(JSONValue.type(of: parsed["n"]!), .null)
        XCTAssertEqual(JSONValue.type(of: parsed["a"]!), .array)
        XCTAssertEqual(JSONValue.type(of: parsed["o"]!), .object)
    }

    func testJSONValueRoundTripsThroughAnyValue() throws {
        let line = #"{"b":true,"i":1,"d":2.5,"s":"héllo 世界","n":null,"a":[1,false],"o":{"k":"v"}}"#
        let parsed = try XCTUnwrap(
            JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any]
        )
        let value = try JSONValue(any: parsed)
        let encoded = try JSONSerialization.data(withJSONObject: value.anyValue, options: [])
        let reparsed = try XCTUnwrap(
            JSONSerialization.jsonObject(with: encoded) as? [String: Any]
        )
        XCTAssertEqual(try JSONValue(any: reparsed), value)
    }

    func testJSONValueEqualityIsStructural() throws {
        let a = try Fixtures.value(fromJSONLine: #"{"a":[1,{"b":true}],"c":null}"#)
        let b = try Fixtures.value(fromJSONLine: #"{"c":null,"a":[1.0,{"b":true}]}"#)
        XCTAssertEqual(a, b)
    }
}

final class ProtocolMessageTests: XCTestCase {
    private func sampleHello() -> ClientMessage {
        .hello(Hello(
            clientId: "mac-client-1",
            displays: [
                DisplayDescriptor(id: "main", boundsPt: [0, 0, 1440, 900], scale: 1, boundsPx: [0, 0, 1440, 900])
            ],
            capabilities: ["screen": true, "input": true]
        ))
    }

    func testRoundTripThroughEncodedLine() throws {
        let messages: [ClientMessage] = [
            sampleHello(),
            .frame(FrameMessage(ts: 1.5, displayId: "main", keyframe: true, imageBase64: "aGVsbG8=")),
            .frame(FrameMessage(ts: 2.0, displayId: "main", keyframe: false, tiles: [[0, 0, 16, 16]])),
            .frame(FrameMessage(ts: 3.0, displayId: "main")),
            .audioUL(AudioMessage(ts: 1, pcmBase64: "AAAA", sampleRate: 16000)),
            .text(TextMessage(ts: 4.5, text: "héllo 世界\nline two")),
            .userTakeover(UserTakeover(ts: 5)),
            .confirmResponse(ConfirmResponse(requestId: "r1", allow: false)),
            .ping(Ping()),
            .ping(Ping(ts: 9.5)),
            .stop(StopMessage()),
            .stop(StopMessage(reason: "user pressed stop")),
        ]
        for message in messages {
            let line = try message.jsonString()
            XCTAssertFalse(line.contains("\n"), "encoded line must be single-line")
            XCTAssertEqual(try ClientMessage.decode(line: line), message)
        }

        let serverMessages: [ServerMessage] = [
            .welcome(Welcome(
                protoVer: 1,
                sessionId: "abc123",
                serverManifest: .object(["actor": .object(["model": .string("scripted-v0")]), "roles": .object([:])])
            )),
            .action(ActionMessage(line: "click 573 145", seq: 4, ts: 1.0)),
            .action(ActionMessage(line: "type \"Hi\"", seq: 1)),
            .overlay(OverlayMessage(op: .clear)),
            .overlay(OverlayMessage(op: .text, payload: .object(["text": .string("hi")]))),
            .audioDL(AudioMessage(ts: 1, pcmBase64: "BBBB", sampleRate: 24000)),
            .confirmRequest(ConfirmRequest(requestId: "r1", verb: "delete", description: "Delete 3 files")),
            .status(StatusMessage(state: .idle, model: "scripted-v0", usage: .object(["steps": .number(4)]))),
            .status(StatusMessage(state: .listening)),
            .stop(StopMessage(reason: "safety")),
            .pong(Pong(ts: 9.5)),
            .pong(Pong()),
            .error(ErrorInfo(code: "unknown_goal", message: "no scripted task matches 'x'")),
        ]
        for message in serverMessages {
            let line = try message.jsonString()
            XCTAssertEqual(try ServerMessage.decode(line: line), message)
        }
    }

    func testJsonLineEndsWithSingleNewline() throws {
        let data = try sampleHello().jsonLine()
        XCTAssertEqual(data.last, 0x0A)
        XCTAssertEqual(data.filter { $0 == 0x0A }.count, 1)
        XCTAssertEqual(try ClientMessage.decode(line: data), sampleHello())
    }

    func testWrongDirectionIsRejected() throws {
        let helloLine = try sampleHello().jsonString()
        XCTAssertThrowsError(try ServerMessage.decode(line: helloLine)) { error in
            XCTAssertEqual(error as? ProtocolError, .wrongDirection(type: "hello", direction: .serverToClient))
        }
        let actionLine = try ServerMessage.action(ActionMessage(line: "click 1 1", seq: 1)).jsonString()
        XCTAssertThrowsError(try ClientMessage.decode(line: actionLine)) { error in
            XCTAssertEqual(error as? ProtocolError, .wrongDirection(type: "action", direction: .clientToServer))
        }
    }

    func testUnknownTypeAndMalformedLines() throws {
        XCTAssertThrowsError(try ClientMessage.decode(line: #"{"type":"nope"}"#)) { error in
            XCTAssertEqual(error as? ProtocolError, .unknownType("nope"))
        }
        XCTAssertThrowsError(try ClientMessage.decode(line: "{oops"))
        XCTAssertThrowsError(try ClientMessage.decode(line: "   ")) { error in
            XCTAssertEqual(error as? ProtocolError, .emptyMessage)
        }
        XCTAssertThrowsError(try ClientMessage.decode(line: "[1,2]")) { error in
            XCTAssertEqual(error as? ProtocolError, .notAnObject)
        }
        XCTAssertThrowsError(try ClientMessage.decode(line: Data([0xFF, 0xFE])))
    }

    func testDecodeFromDataWithTrailingNewline() throws {
        let data = try sampleHello().jsonLine()
        XCTAssertEqual(try ClientMessage.decode(line: data), sampleHello())
    }
}

final class NDJSONLineBufferTests: XCTestCase {
    private func helloMessage() -> ClientMessage {
        .hello(Hello(
            clientId: "c1",
            displays: [
                DisplayDescriptor(id: "main", boundsPt: [0, 0, 1440, 900], scale: 1, boundsPx: [0, 0, 1440, 900])
            ],
            capabilities: ["screen": true]
        ))
    }

    private func textMessage(_ text: String) -> ClientMessage {
        .text(TextMessage(ts: 1.0, text: text))
    }

    func testPartialThenComplete() throws {
        var buffer = NDJSONLineBuffer()
        let line = try helloMessage().jsonLine()
        XCTAssertEqual(try buffer.append(line.prefix(10)), [])
        XCTAssertEqual(buffer.pendingBytes, 10)
        let lines = try buffer.append(line.dropFirst(10))
        XCTAssertEqual(lines.count, 1)
        XCTAssertEqual(buffer.pendingBytes, 0)
        XCTAssertEqual(try ClientMessage.decode(line: lines[0]), helloMessage())
    }

    func testMultipleMessagesSingleFeed() throws {
        var buffer = NDJSONLineBuffer()
        let data = try helloMessage().jsonLine() + textMessage("hi").jsonLine()
        let lines = try buffer.append(data)
        XCTAssertEqual(lines.count, 2)
        XCTAssertEqual(try ClientMessage.decode(line: lines[0]), helloMessage())
        XCTAssertEqual(try ClientMessage.decode(line: lines[1]), textMessage("hi"))
    }

    func testSplitAtEveryByteBoundaryHandlesMultibyteUTF8() throws {
        let message = textMessage("héllo 世界")
        let raw = try message.jsonLine()
        for cut in 1..<raw.count {
            var buffer = NDJSONLineBuffer()
            var lines = try buffer.append(raw.prefix(cut))
            lines += try buffer.append(raw.suffix(from: raw.startIndex + cut))
            XCTAssertEqual(lines.count, 1, "cut \(cut)")
            XCTAssertEqual(try ClientMessage.decode(line: lines[0]), message, "cut \(cut)")
            XCTAssertEqual(buffer.pendingBytes, 0, "cut \(cut)")
        }
    }

    func testBlankLinesSkippedAndCRLFHandled() throws {
        var buffer = NDJSONLineBuffer()
        var line = try helloMessage().jsonLine()
        line.removeLast()  // drop \n
        line.append(contentsOf: [0x0D, 0x0A])
        let lines = try buffer.append(Data("\n\r\n \t\n".utf8) + line)
        XCTAssertEqual(lines.count, 1)
        XCTAssertEqual(try ClientMessage.decode(line: lines[0]), helloMessage())
    }

    func testOversizeWithoutNewlineThrows() throws {
        var buffer = NDJSONLineBuffer(maxLineBytes: 32)
        XCTAssertThrowsError(try buffer.append(Data(repeating: 0x78, count: 33))) { error in
            XCTAssertEqual(error as? ProtocolError, .lineTooLong(32))
        }
    }

    func testOversizeLineWithNewlineThrows() throws {
        var buffer = NDJSONLineBuffer(maxLineBytes: 32)
        var data = Data(repeating: 0x78, count: 33)
        data.append(0x0A)
        XCTAssertThrowsError(try buffer.append(data))
    }

    func testInvalidJSONLineSurfacesOnDecode() throws {
        var buffer = NDJSONLineBuffer()
        let lines = try buffer.append(Data("{oops}\n".utf8))
        XCTAssertEqual(lines.count, 1)
        XCTAssertThrowsError(try ClientMessage.decode(line: lines[0]))
    }
}
