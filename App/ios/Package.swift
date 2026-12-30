// swift-tools-version: 5.9
import PackageDescription

// Foundation-only policies are tested without launching the app, using a signing
// identity, contacting the site or mounting a user's WebKit data store.
let package = Package(
    name: "SnowCore",
    platforms: [.macOS(.v13), .iOS(.v16)],
    targets: [
        .target(name: "SnowCore", path: "Core"),
        .testTarget(name: "SnowCoreTests", dependencies: ["SnowCore"], path: "CoreTests")
    ]
)
