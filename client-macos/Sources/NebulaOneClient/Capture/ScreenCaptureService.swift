#if canImport(ScreenCaptureKit)
import Foundation
import CoreGraphics
import CoreMedia
import CoreVideo
import ScreenCaptureKit

/// A captured frame that passed the change gate (keyframe or non-empty tiles).
public struct CapturedFrame: Sendable, Equatable {
    public let displayId: String
    public let timestampMs: Double
    public let keyframe: Bool
    public let tiles: [TileRect]
    public let changedFraction: Double

    public init(displayId: String, timestampMs: Double, keyframe: Bool, tiles: [TileRect], changedFraction: Double) {
        self.displayId = displayId
        self.timestampMs = timestampMs
        self.keyframe = keyframe
        self.tiles = tiles
        self.changedFraction = changedFraction
    }
}

/// ScreenCaptureKit capture driver for macOS 26+.
///
/// - Discovers every display and publishes their `DisplayInfo` manifest.
/// - Streams each display at `configuration.fps` in 32BGRA at native pixel size
///   (display points x `SCContentFilter.pointPixelScale`).
/// - Every delivered frame goes through an in-memory `FrameGate`; only keyframes
///   and frames with changed tiles reach `onFrame`.
/// - Pixel buffers live only in memory: nothing is written to disk.
/// - `stop()` tears the streams down (used for pause and shutdown); the next
///   `start()` re-discovers displays and the first frame is a keyframe again.
public final class ScreenCaptureService: NSObject, CaptureDriver, @unchecked Sendable {
    private final class ActiveDisplay {
        let stream: SCStream
        let output: StreamOutput

        init(stream: SCStream, output: StreamOutput) {
            self.stream = stream
            self.output = output
        }
    }

    private final class StreamOutput: NSObject, SCStreamOutput {
        private let handler: @Sendable (CMSampleBuffer) -> Void

        init(handler: @escaping @Sendable (CMSampleBuffer) -> Void) {
            self.handler = handler
        }

        func stream(
            _ stream: SCStream,
            didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
            of type: SCStreamOutputType
        ) {
            guard type == .screen, sampleBuffer.isValid else { return }
            guard let attachmentsArray = CMSampleBufferGetSampleAttachmentsArray(
                sampleBuffer,
                createIfNecessary: false
            ) as? [[SCStreamFrameInfo: Any]],
                let attachments = attachmentsArray.first,
                let statusRaw = attachments[SCStreamFrameInfo.status] as? Int,
                let status = SCFrameStatus(rawValue: statusRaw),
                status == .complete
            else {
                return
            }
            handler(sampleBuffer)
        }
    }

    public let configuration: CaptureConfiguration
    private let onFrame: @Sendable (CapturedFrame) -> Void
    private let queue = DispatchQueue(label: "nebulaone.capture", qos: .userInitiated)
    private let lock = NSLock()
    private var active: [String: ActiveDisplay] = [:]
    private var discoveredDisplays: [DisplayInfo] = []
    private var running = false

    public init(
        configuration: CaptureConfiguration,
        onFrame: @escaping @Sendable (CapturedFrame) -> Void
    ) {
        self.configuration = configuration
        self.onFrame = onFrame
        super.init()
    }

    /// Display manifest discovered by the most recent `start()`.
    public var displays: [DisplayInfo] {
        lock.lock()
        defer { lock.unlock() }
        return discoveredDisplays
    }

    public func start() async throws {
        lock.lock()
        if running {
            lock.unlock()
            return
        }
        running = true
        lock.unlock()

        do {
            let content = try await SCShareableContent.excludingDesktopWindows(
                false,
                onScreenWindowsOnly: true
            )
            guard !content.displays.isEmpty else {
                throw CaptureError.noDisplays
            }

            var newActive: [String: ActiveDisplay] = [:]
            var infos: [DisplayInfo] = []
            do {
                for display in content.displays {
                    let filter = SCContentFilter(display: display, excludingWindows: [])
                    // pointPixelScale is the backing scale factor (2.0 Retina, 1.0 otherwise).
                    let rawScale = Double(filter.pointPixelScale)
                    let scale = (rawScale.isFinite && rawScale > 0) ? rawScale : 1.0
                    let info = try Self.displayInfo(for: display, scale: scale)
                    let streamConfig = SCStreamConfiguration()
                    let pixels = info.boundsPx
                    streamConfig.width = pixels.width
                    streamConfig.height = pixels.height
                    streamConfig.minimumFrameInterval = CMTime(
                        value: 1,
                        timescale: CMTimeScale(configuration.fps)
                    )
                    streamConfig.pixelFormat = kCVPixelFormatType_32BGRA
                    streamConfig.showsCursor = configuration.showsCursor
                    streamConfig.queueDepth = 3
                    streamConfig.capturesAudio = false

                    let gate = FrameGate(config: configuration.tileConfig)
                    let output = StreamOutput { [weak self] sampleBuffer in
                        self?.handleSampleBuffer(sampleBuffer, displayId: info.id, gate: gate)
                    }
                    let stream = SCStream(filter: filter, configuration: streamConfig, delegate: nil)
                    try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: queue)
                    try await stream.startCapture()
                    newActive[info.id] = ActiveDisplay(stream: stream, output: output)
                    infos.append(info)
                }
            } catch {
                for entry in newActive.values {
                    try? await entry.stream.stopCapture()
                }
                throw error
            }

            lock.lock()
            active = newActive
            discoveredDisplays = infos
            lock.unlock()
        } catch {
            lock.lock()
            running = false
            lock.unlock()
            throw error
        }
    }

    public func stop() async throws {
        lock.lock()
        let entries = Array(active.values)
        active = [:]
        running = false
        lock.unlock()

        var firstError: Error?
        for entry in entries {
            do {
                try await entry.stream.stopCapture()
            } catch {
                if firstError == nil {
                    firstError = error
                }
            }
        }
        if let firstError {
            throw firstError
        }
    }

    private var isRunning: Bool {
        lock.lock()
        defer { lock.unlock() }
        return running
    }

    private func handleSampleBuffer(_ sampleBuffer: CMSampleBuffer, displayId: String, gate: FrameGate) {
        guard isRunning else { return }
        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
        guard let baseAddress = CVPixelBufferGetBaseAddress(pixelBuffer) else { return }
        let width = CVPixelBufferGetWidth(pixelBuffer)
        let height = CVPixelBufferGetHeight(pixelBuffer)
        let bytesPerRow = CVPixelBufferGetBytesPerRow(pixelBuffer)
        guard let result = try? gate.evaluate(
            width: width,
            height: height,
            bytesPerRow: bytesPerRow,
            baseAddress: UnsafeRawPointer(baseAddress)
        ) else {
            return
        }
        guard result.keyframe || !result.tiles.isEmpty else { return }
        let frame = CapturedFrame(
            displayId: displayId,
            timestampMs: ProcessInfo.processInfo.systemUptime * 1000.0,
            keyframe: result.keyframe,
            tiles: result.tiles,
            changedFraction: result.changedFraction
        )
        onFrame(frame)
    }

    /// Build the client-side display description for an `SCDisplay`.
    ///
    /// `SCDisplay.frame` is in global points (origin at the primary display's
    /// top-left, y down). `SCDisplay.width`/`height` are also points, so the
    /// pixel size comes from `scale` (`SCContentFilter.pointPixelScale`).
    static func displayInfo(for display: SCDisplay, scale: Double) throws -> DisplayInfo {
        let frameRect = display.frame
        let boundsPt: RectD
        if frameRect.width > 0, frameRect.height > 0 {
            boundsPt = RectD(
                x: Double(frameRect.origin.x),
                y: Double(frameRect.origin.y),
                width: Double(frameRect.width),
                height: Double(frameRect.height)
            )
        } else {
            boundsPt = RectD(
                x: Double(frameRect.origin.x),
                y: Double(frameRect.origin.y),
                width: Double(display.width),
                height: Double(display.height)
            )
        }
        let id = display.displayID == CGMainDisplayID() ? "main" : "display-\(display.displayID)"
        return try DisplayInfo(id: id, boundsPt: boundsPt, scale: scale)
    }
}
#endif
