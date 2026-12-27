// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "TheProgressBar",
    platforms: [.macOS(.v14)],
    targets: [.executableTarget(name: "ProgressBar", path: "Sources")]
)
