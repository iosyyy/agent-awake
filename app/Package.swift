// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "AgentAwake",
    platforms: [.macOS(.v13)],
    targets: [
        .target(name: "AgentAwakeKit"),
        .executableTarget(name: "AgentAwake", dependencies: ["AgentAwakeKit"]),
        // Development only: draws the panel in every state to PNG files.
        .executableTarget(name: "Snapshots", dependencies: ["AgentAwakeKit"]),
        .testTarget(name: "AgentAwakeKitTests", dependencies: ["AgentAwakeKit"]),
    ]
)
