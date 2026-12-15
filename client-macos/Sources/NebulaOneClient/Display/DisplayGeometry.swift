import Foundation

/// Error thrown when a display descriptor or coordinate is invalid.
public enum GeometryError: Error, Equatable, Sendable {
    case invalidDisplay(String)
    case normalizedOutOfRange(nx: Int, ny: Int)
}

/// Rectangle [x, y, width, height] in global points
/// (origin at the top-left of the primary display, y growing downward).
public struct RectD: Sendable, Equatable {
    public var x: Double
    public var y: Double
    public var width: Double
    public var height: Double

    public init(x: Double, y: Double, width: Double, height: Double) {
        self.x = x
        self.y = y
        self.width = width
        self.height = height
    }
}

/// Display-local pixel rectangle [x, y, width, height].
public struct PixelRect: Sendable, Equatable {
    public var x: Int
    public var y: Int
    public var width: Int
    public var height: Int

    public init(x: Int, y: Int, width: Int, height: Int) {
        self.x = x
        self.y = y
        self.width = width
        self.height = height
    }
}

/// Display-local pixel coordinate.
public struct PixelPoint: Sendable, Equatable {
    public var x: Int
    public var y: Int

    public init(x: Int, y: Int) {
        self.x = x
        self.y = y
    }
}

/// Global point coordinate (the space macOS event injection uses).
public struct PointD: Sendable, Equatable {
    public var x: Double
    public var y: Double

    public init(x: Double, y: Double) {
        self.x = x
        self.y = y
    }
}

/// Normalized action coordinate, 0...1000 inclusive per axis.
public struct NormalizedPoint: Sendable, Equatable {
    public var nx: Int
    public var ny: Int

    public init(nx: Int, ny: Int) {
        self.nx = nx
        self.ny = ny
    }
}

/// Round half to even, matching Python's built-in ``round``.
@inline(__always)
func roundHalfEven(_ value: Double) -> Int {
    Int(value.rounded(.toNearestOrEven))
}

/// A display known to the client.
///
/// Conventions (shared with ``server/src/nebulaone_server/display.py`` and
/// ``fixtures/display_cases.json``):
/// - ``boundsPt`` is in global points; points are the only globally consistent
///   space across mixed-DPI displays.
/// - ``boundsPx`` is the display-local pixel rect ``[0, 0, w_px, h_px]`` with
///   ``w_px = round(boundsPt.width * scale)`` (half to even).
/// - Normalized coordinates map to display-local pixels by
///   ``round_half_even(norm * (size_px - 1) / 1000)``.
public struct DisplayInfo: Sendable, Equatable {
    public let id: String
    public let boundsPt: RectD
    public let scale: Double

    public init(id: String, boundsPt: RectD, scale: Double) throws {
        guard !id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw GeometryError.invalidDisplay("display id must be a non-empty string")
        }
        guard boundsPt.x.isFinite, boundsPt.y.isFinite,
              boundsPt.width.isFinite, boundsPt.height.isFinite else {
            throw GeometryError.invalidDisplay("bounds_pt values must be finite numbers")
        }
        guard boundsPt.width > 0, boundsPt.height > 0 else {
            throw GeometryError.invalidDisplay("bounds_pt width and height must be > 0")
        }
        guard scale.isFinite, scale > 0 else {
            throw GeometryError.invalidDisplay("scale must be a finite number > 0")
        }
        self.id = id
        self.boundsPt = boundsPt
        self.scale = scale
    }

    /// Display-local pixel rect ``[0, 0, w_px, h_px]``.
    public var boundsPx: PixelRect {
        PixelRect(
            x: 0,
            y: 0,
            width: roundHalfEven(boundsPt.width * scale),
            height: roundHalfEven(boundsPt.height * scale)
        )
    }

    /// ``hello.displays[]`` entry for this display (protocol v1).
    public var descriptor: DisplayDescriptor {
        let px = boundsPx
        return DisplayDescriptor(
            id: id,
            boundsPt: [boundsPt.x, boundsPt.y, boundsPt.width, boundsPt.height],
            scale: scale,
            boundsPx: [0, 0, Double(px.width), Double(px.height)]
        )
    }
}

/// Coordinate mapping shared by every client component.
public enum DisplayGeometry {
    /// Normalized 0...1000 -> display-local pixel index.
    public static func localPixel(display: DisplayInfo, nx: Int, ny: Int) throws -> PixelPoint {
        try checkNormalized(nx: nx, ny: ny)
        let px = display.boundsPx
        let x = roundHalfEven(Double(nx) * Double(px.width - 1) / 1000.0)
        let y = roundHalfEven(Double(ny) * Double(px.height - 1) / 1000.0)
        return PixelPoint(x: x, y: y)
    }

    /// Normalized 0...1000 -> global points at the center of the target pixel.
    public static func globalPoint(display: DisplayInfo, nx: Int, ny: Int) throws -> PointD {
        let local = try localPixel(display: display, nx: nx, ny: ny)
        let b = display.boundsPt
        return PointD(
            x: b.x + (Double(local.x) + 0.5) / display.scale,
            y: b.y + (Double(local.y) + 0.5) / display.scale
        )
    }

    /// Display-local pixel -> normalized 0...1000 (clamped to the valid range).
    public static func normalized(display: DisplayInfo, localPixelX px: Int, localPixelY py: Int) -> NormalizedPoint {
        let b = display.boundsPx
        let nx = clamp(roundHalfEven(Double(px) * 1000.0 / Double(b.width - 1)), 0, 1000)
        let ny = clamp(roundHalfEven(Double(py) * 1000.0 / Double(b.height - 1)), 0, 1000)
        return NormalizedPoint(nx: nx, ny: ny)
    }

    /// Display whose global point bounds contain ``point`` (x/y half-open).
    public static func display(atPoint point: PointD, in displays: [DisplayInfo]) -> DisplayInfo? {
        displays.first { d in
            let b = d.boundsPt
            return point.x >= b.x && point.x < b.x + b.width
                && point.y >= b.y && point.y < b.y + b.height
        }
    }

    private static func checkNormalized(nx: Int, ny: Int) throws {
        guard (0...1000).contains(nx), (0...1000).contains(ny) else {
            throw GeometryError.normalizedOutOfRange(nx: nx, ny: ny)
        }
    }

    private static func clamp(_ value: Int, _ lo: Int, _ hi: Int) -> Int {
        min(max(value, lo), hi)
    }
}
