import Foundation

public enum CaptureError: Error, Equatable, Sendable {
    case invalidFPS(Int)
    case invalidTransition(from: String, action: String)
    case noDisplays
}

/// Capture settings: frame rate, cursor visibility and the tile gate configuration.
///
/// The default 3 fps sits inside the M1 target band of 2-5 fps; the allowed range
/// (1-30 fps) covers the "fastest mode" up to 30 fps from the plan.
public struct CaptureConfiguration: Sendable, Equatable {
    public static let minFPS = 1
    public static let maxFPS = 30
    public static let defaultFPS = 3

    public let fps: Int
    public let showsCursor: Bool
    public let tileConfig: TileConfig

    public init(
        fps: Int = CaptureConfiguration.defaultFPS,
        showsCursor: Bool = false,
        tileConfig: TileConfig = .standard
    ) throws {
        guard (CaptureConfiguration.minFPS...CaptureConfiguration.maxFPS).contains(fps) else {
            throw CaptureError.invalidFPS(fps)
        }
        self.fps = fps
        self.showsCursor = showsCursor
        self.tileConfig = tileConfig
    }

    /// Frame period in seconds (1 / fps).
    public var frameIntervalSeconds: Double {
        1.0 / Double(fps)
    }
}
