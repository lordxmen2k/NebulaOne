import Synchronization

/// Changed tile rectangle in display-local pixel coordinates.
public struct TileRect: Sendable, Equatable {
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

public enum FrameError: Error, Equatable, Sendable {
    case invalidWidth(Int)
    case invalidHeight(Int)
    case bytesPerRowTooSmall(bytesPerRow: Int, minimum: Int)
    case bufferTooSmall(needed: Int, got: Int)
    case invalidConfig(String)
}

/// Tile gate configuration. Mirrors ``server/src/nebulaone_server/perception.py``.
public struct TileConfig: Sendable, Equatable {
    public static let subGrid = 4
    public static let lattice = 4
    public static let samplesPerSubBlock = lattice * lattice
    public static let signatureBytes = subGrid * subGrid * 3
    public static let maxThreshold = 255 * 3

    public let tileSize: Int
    public let threshold: Int
    public let keyframeFraction: Double

    /// Default configuration: 96 px tiles, threshold 24, keyframe at 50 % changed tiles.
    public static let standard: TileConfig = {
        // The default values are validated by CaptureAndGateTests.
        do {
            return try TileConfig()
        } catch {
            fatalError("standard TileConfig must be valid: \(error)")
        }
    }()

    public init(tileSize: Int = 96, threshold: Int = 24, keyframeFraction: Double = 0.5) throws {
        guard tileSize >= TileConfig.subGrid else {
            throw FrameError.invalidConfig("tile_size must be >= \(TileConfig.subGrid)")
        }
        guard (1...TileConfig.maxThreshold).contains(threshold) else {
            throw FrameError.invalidConfig("threshold must be in 1...\(TileConfig.maxThreshold)")
        }
        guard keyframeFraction.isFinite, keyframeFraction > 0, keyframeFraction <= 1 else {
            throw FrameError.invalidConfig("keyframe_fraction must be in (0, 1]")
        }
        self.tileSize = tileSize
        self.threshold = threshold
        self.keyframeFraction = keyframeFraction
    }
}

public struct GateResult: Sendable, Equatable {
    public let keyframe: Bool
    public let tiles: [TileRect]
    public let changedFraction: Double

    public init(keyframe: Bool, tiles: [TileRect], changedFraction: Double) {
        self.keyframe = keyframe
        self.tiles = tiles
        self.changedFraction = changedFraction
    }
}

/// Stateful changed-frame detector. Holds only in-memory signatures (never writes to disk).
///
/// Algorithm (v1) — identical to the Python reference:
/// - Frame split into ``tileSize`` square tiles, edge tiles clipped, row-major order.
/// - Each tile split into 4 x 4 sub-blocks using ``edge(i) = (i * side) / 4``.
/// - Each sub-block sampled on a 4 x 4 lattice at offset ``((2k + 1) * n) / 8``.
/// - Sub-block signature = mean of the 16 samples per channel ``(sum + 8) / 16``,
///   laid out as (R, G, B) for sub-block ``sy * 4 + sx`` => 48 bytes per tile.
/// - A tile changed when any sub-block has ``|dR| + |dG| + |dB| >= threshold``.
/// - Changed fraction >= ``keyframeFraction`` => keyframe (``tiles`` empty).
///   First frame (or after ``reset()`` / a resolution change) => keyframe, fraction 1.0.
public final class FrameGate: Sendable {
    private struct State: Sendable {
        var previous: [UInt8]?
        var width: Int = 0
        var height: Int = 0
    }

    public let config: TileConfig
    private let state: Mutex<State>

    public init(config: TileConfig = .standard) {
        self.config = config
        self.state = Mutex(State())
    }

    /// Forget the previous frame; the next evaluated frame becomes a keyframe.
    public func reset() {
        state.withLock { s in
            s.previous = nil
            s.width = 0
            s.height = 0
        }
    }

    /// Evaluate a frame from a byte array (stride defaults to width * 4).
    public func evaluate(width: Int, height: Int, data: [UInt8], bytesPerRow: Int? = nil) throws -> GateResult {
        let stride = bytesPerRow ?? width * 4
        try Self.validateFrame(width: width, height: height, bytesPerRow: stride)
        let needed = (height - 1) * stride + width * 4
        guard data.count >= needed else {
            throw FrameError.bufferTooSmall(needed: needed, got: data.count)
        }
        return try data.withUnsafeBytes { raw -> GateResult in
            guard let base = raw.baseAddress else {
                throw FrameError.bufferTooSmall(needed: needed, got: 0)
            }
            return try evaluate(
                width: width,
                height: height,
                bytesPerRow: stride,
                baseAddress: UnsafeRawPointer(base)
            )
        }
    }

    /// Evaluate a frame from a raw pointer (used by the capture path; no length check possible).
    public func evaluate(width: Int, height: Int, bytesPerRow: Int? = nil, baseAddress: UnsafeRawPointer) throws -> GateResult {
        let cfg = config
        let stride = bytesPerRow ?? width * 4
        try Self.validateFrame(width: width, height: height, bytesPerRow: stride)
        let cols = (width + cfg.tileSize - 1) / cfg.tileSize
        let rows = (height + cfg.tileSize - 1) / cfg.tileSize
        let signature = try Self.frameSignature(
            width: width,
            height: height,
            baseAddress: baseAddress,
            bytesPerRow: stride,
            tileSize: cfg.tileSize
        )
        return state.withLock { st -> GateResult in
            if st.previous != nil && (st.width != width || st.height != height) {
                st.previous = nil
            }
            let previous = st.previous
            st.previous = signature
            st.width = width
            st.height = height
            guard let previous else {
                return GateResult(keyframe: true, tiles: [], changedFraction: 1.0)
            }

            let total = cols * rows
            var changed: [TileRect] = []
            let threshold = cfg.threshold
            for ty in 0..<rows {
                let y0 = ty * cfg.tileSize
                let th = min(cfg.tileSize, height - y0)
                for tx in 0..<cols {
                    let index = ty * cols + tx
                    let base = index * TileConfig.signatureBytes
                    var tileChanged = false
                    for s in 0..<(TileConfig.subGrid * TileConfig.subGrid) {
                        let p = base + s * 3
                        let delta = abs(Int(signature[p]) - Int(previous[p]))
                            + abs(Int(signature[p + 1]) - Int(previous[p + 1]))
                            + abs(Int(signature[p + 2]) - Int(previous[p + 2]))
                        if delta >= threshold {
                            tileChanged = true
                            break
                        }
                    }
                    if tileChanged {
                        let x0 = tx * cfg.tileSize
                        let tw = min(cfg.tileSize, width - x0)
                        changed.append(TileRect(x: x0, y: y0, width: tw, height: th))
                    }
                }
            }
            let fraction = Double(changed.count) / Double(total)
            if fraction >= cfg.keyframeFraction {
                return GateResult(keyframe: true, tiles: [], changedFraction: fraction)
            }
            return GateResult(keyframe: false, tiles: changed, changedFraction: fraction)
        }
    }

    // MARK: - Signature computation

    /// Signature bytes for every tile of a frame (row-major tiles, 48 bytes each).
    public static func frameSignature(
        width: Int,
        height: Int,
        baseAddress: UnsafeRawPointer,
        bytesPerRow: Int? = nil,
        tileSize: Int
    ) throws -> [UInt8] {
        let stride = bytesPerRow ?? width * 4
        try validateFrame(width: width, height: height, bytesPerRow: stride)
        guard tileSize >= TileConfig.subGrid else {
            throw FrameError.invalidConfig("tile_size must be >= \(TileConfig.subGrid)")
        }
        let cols = (width + tileSize - 1) / tileSize
        let rows = (height + tileSize - 1) / tileSize
        var out: [UInt8] = []
        out.reserveCapacity(cols * rows * TileConfig.signatureBytes)
        for ty in 0..<rows {
            let y0 = ty * tileSize
            let th = min(tileSize, height - y0)
            for tx in 0..<cols {
                let x0 = tx * tileSize
                let tw = min(tileSize, width - x0)
                out.append(contentsOf: tileSignature(
                    base: baseAddress,
                    tileX: x0,
                    tileY: y0,
                    tileWidth: tw,
                    tileHeight: th,
                    bytesPerRow: stride
                ))
            }
        }
        return out
    }

    private static func tileSignature(
        base: UnsafeRawPointer,
        tileX: Int,
        tileY: Int,
        tileWidth: Int,
        tileHeight: Int,
        bytesPerRow: Int
    ) -> [UInt8] {
        let subGrid = TileConfig.subGrid
        let lattice = TileConfig.lattice
        let samples = TileConfig.samplesPerSubBlock
        let half = samples / 2
        var sig = [UInt8](repeating: 0, count: TileConfig.signatureBytes)
        var out = 0
        for sy in 0..<subGrid {
            let by0 = tileY + (sy * tileHeight) / subGrid
            let by1 = tileY + ((sy + 1) * tileHeight) / subGrid
            let bh = by1 - by0
            for sx in 0..<subGrid {
                let bx0 = tileX + (sx * tileWidth) / subGrid
                let bx1 = tileX + ((sx + 1) * tileWidth) / subGrid
                let bw = bx1 - bx0
                if bw <= 0 || bh <= 0 {
                    out += 3
                    continue
                }
                var sumR = 0
                var sumG = 0
                var sumB = 0
                for j in 0..<lattice {
                    let y = by0 + ((2 * j + 1) * bh) / (2 * lattice)
                    let rowBase = bytesPerRow * y
                    for i in 0..<lattice {
                        let x = bx0 + ((2 * i + 1) * bw) / (2 * lattice)
                        let offset = rowBase + x * 4
                        sumB += Int(base.load(fromByteOffset: offset, as: UInt8.self))
                        sumG += Int(base.load(fromByteOffset: offset + 1, as: UInt8.self))
                        sumR += Int(base.load(fromByteOffset: offset + 2, as: UInt8.self))
                    }
                }
                sig[out] = UInt8((sumR + half) / samples)
                sig[out + 1] = UInt8((sumG + half) / samples)
                sig[out + 2] = UInt8((sumB + half) / samples)
                out += 3
            }
        }
        return sig
    }

    static func validateFrame(width: Int, height: Int, bytesPerRow: Int) throws {
        guard width >= 1 else { throw FrameError.invalidWidth(width) }
        guard height >= 1 else { throw FrameError.invalidHeight(height) }
        let minimum = width * 4
        guard bytesPerRow >= minimum else {
            throw FrameError.bytesPerRowTooSmall(bytesPerRow: bytesPerRow, minimum: minimum)
        }
    }
}
