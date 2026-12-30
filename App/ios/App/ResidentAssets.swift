import CryptoKit
import Foundation

/// The signed app bundle is the trust root. An untrusted path is only used as
/// a dictionary key. File names are SHA-256 digests from the packaged manifest.
actor ResidentAssets {
    struct Entry: Decodable {
        let public_url: String
        let bytes: Int
        let sha256: String
    }
    struct Manifest: Decodable {
        let schema_version: String
        let assets: [Entry]
        let reviewed: Bool
    }
    private let directory: URL
    private let files: [String: Entry]

    init?(bundle: Bundle = .main) {
        guard let url = bundle.url(forResource: "manifest", withExtension: "json", subdirectory: "Resident"),
              let data = try? Data(contentsOf: url), data.count <= 4 * 1024 * 1024,
              let info = try? JSONDecoder().decode(Manifest.self, from: data),
              info.schema_version == "project-snow-ios-resident-1" else { return nil }
        #if !DEBUG
        guard info.reviewed else { return nil }
        #endif
        var accepted = [String: Entry]()
        for entry in info.assets {
            guard SnowPolicy.mime(entry.public_url) != nil, accepted[entry.public_url] == nil,
                  (1...16 * 1024 * 1024).contains(entry.bytes),
                  SnowPolicy.matches(entry.sha256, "[a-f0-9]{64}") else { return nil }
            accepted[entry.public_url] = entry
        }
        directory = url.deletingLastPathComponent()
        files = accepted
    }

    func read(_ path: String) -> [String: String]? {
        guard let entry = files[path], let mime = SnowPolicy.mime(path) else { return nil }
        let url = directory.appendingPathComponent(entry.sha256)
        guard let file = try? url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey]),
              file.isRegularFile == true, file.isSymbolicLink != true, file.fileSize == entry.bytes,
              let data = try? Data(contentsOf: url, options: .mappedIfSafe), data.count == entry.bytes,
              SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == entry.sha256
        else { return nil }
        return ["mime": mime, "base64": data.base64EncodedString()]
    }
}
