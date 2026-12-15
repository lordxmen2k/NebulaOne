// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "NebulaOneClient",
    platforms: [.macOS("26.0")],
    products: [
        .library(name: "NebulaOneClient", targets: ["NebulaOneClient"]),
    ],
    targets: [
        .target(
            name: "NebulaOneClient",
            path: "Sources/NebulaOneClient"
        ),
        .testTarget(
            name: "NebulaOneClientTests",
            dependencies: ["NebulaOneClient"],
            path: "Tests/NebulaOneClientTests"
        ),
    ],
    swiftLanguageModes: [.v6]
)
