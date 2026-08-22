// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "PokeTokenBar",
    platforms: [.macOS(.v14)],
    targets: [
        // Platform-neutral interoperability core: portable save, event ledger,
        // reconciliation, trade/sync protocols and their crypto.
        //
        // Kept out of the app target on purpose. It imports only Foundation,
        // CryptoKit and Network, so it builds and its checks run under a
        // Command Line Tools install with no Xcode present — which is also what
        // makes it shareable with the Windows port as an executable spec.
        .target(
            name: "PokeTokenBarKit",
            path: "Sources/PokeTokenBarKit"
        ),
        .executableTarget(
            name: "PokeTokenBar",
            dependencies: ["PokeTokenBarKit"],
            path: "Sources/PokeTokenBar",
            linkerSettings: [.linkedLibrary("sqlite3")]
        ),
        // Verification suite for PokeTokenBarKit, written as a plain executable
        // rather than an XCTest bundle: XCTest ships with Xcode, and this has to
        // stay runnable on a machine that only has the Command Line Tools.
        .executableTarget(
            name: "PokeTokenBarKitCheck",
            dependencies: ["PokeTokenBarKit"],
            path: "Sources/PokeTokenBarKitCheck"
        ),
        .testTarget(
            name: "PokeTokenBarTests",
            dependencies: ["PokeTokenBar", "PokeTokenBarKit"],
            path: "Tests/PokeTokenBarTests",
            resources: [
                .copy("Fixtures/CodexFork"),
                .copy("Fixtures/CodexSubagent"),
            ]
        ),
    ]
)
