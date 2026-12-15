import Foundation

/// Incremental newline-delimited JSON framing: bytes in, complete lines out.
///
/// Mirrors `NDJSONDecoder` in `server/src/nebulaone_server/protocol.py`:
/// - a line is complete at `\n` (an immediately preceding `\r` is dropped);
/// - whitespace-only lines are skipped;
/// - lines longer than `maxLineBytes` throw `.lineTooLong`.
///
/// Framing returns raw line bytes; decode them with `ClientMessage.decode(line:)`
/// or `ServerMessage.decode(line:)`.
public struct NDJSONLineBuffer: Sendable {
    private var buffer: [UInt8] = []
    private let maxLineBytes: Int

    public init(maxLineBytes: Int = ProtocolLimits.maxLineBytes) {
        self.maxLineBytes = maxLineBytes
    }

    public var pendingBytes: Int {
        buffer.count
    }

    public mutating func append(_ data: Data) throws -> [Data] {
        buffer.append(contentsOf: data)
        var lines: [Data] = []
        var lineStart = 0
        var index = 0
        while index < buffer.count {
            if buffer[index] == 0x0A {
                let length = index - lineStart
                if length > maxLineBytes {
                    throw ProtocolError.lineTooLong(maxLineBytes)
                }
                var end = index
                if end > lineStart && buffer[end - 1] == 0x0D {
                    end -= 1
                }
                if !NDJSONLineBuffer.isBlank(buffer, lineStart, end) {
                    lines.append(Data(buffer[lineStart..<end]))
                }
                lineStart = index + 1
            }
            index += 1
        }
        if lineStart > 0 {
            buffer.removeFirst(lineStart)
        }
        if buffer.count > maxLineBytes {
            throw ProtocolError.lineTooLong(maxLineBytes)
        }
        return lines
    }

    private static func isBlank(_ bytes: [UInt8], _ start: Int, _ end: Int) -> Bool {
        var i = start
        while i < end {
            let byte = bytes[i]
            if byte != 0x20 && byte != 0x09 && byte != 0x0D {
                return false
            }
            i += 1
        }
        return true
    }
}
