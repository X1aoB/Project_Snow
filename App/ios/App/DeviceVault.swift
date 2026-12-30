import Foundation
import Security

/// A fresh, non-backed-up installation marker prevents a reinstall from
/// inheriting any previous installation's Keychain choices or line envelopes.
final class DeviceVault {
    private enum Failure: Error { case unavailable }
    private let service = "com.projectsnow.mobile.ios.private-v1"
    private(set) var installation: String?

    init() {
        do {
            let manager = FileManager.default
            let root = try manager.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                       appropriateFor: nil, create: true)
            var directory = root.appendingPathComponent("ProjectSnowDevice", isDirectory: true)
            try manager.createDirectory(at: directory, withIntermediateDirectories: true)
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try directory.setResourceValues(values)
            let path = directory.appendingPathComponent("installation")
            if manager.fileExists(atPath: path.path) {
                let value = try String(contentsOf: path, encoding: .utf8)
                guard SnowPolicy.uuid(value) else { return }
                installation = value
            } else {
                let status = SecItemDelete(base as CFDictionary)
                guard status == errSecSuccess || status == errSecItemNotFound else { return }
                let value = UUID().uuidString.lowercased()
                try Data(value.utf8).write(to: path, options: [.atomic, .completeFileProtection])
                installation = value
            }
        } catch { installation = nil }
    }

    private var base: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
         kSecAttrSynchronizable as String: false]
    }

    private func query(_ key: String) throws -> [String: Any] {
        guard let installation else { throw Failure.unavailable }
        var result = base
        result[kSecAttrAccount as String] = installation + ":" + key
        return result
    }

    func read(_ key: String) throws -> Data? {
        var attributes = try query(key)
        attributes[kSecReturnData as String] = true
        attributes[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(attributes as CFDictionary, &item)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = item as? Data else { throw Failure.unavailable }
        return data
    }

    func write(_ data: Data?, key: String) throws {
        let attributes = try query(key)
        guard let data else {
            let status = SecItemDelete(attributes as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure.unavailable }
            return
        }
        let changes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        ]
        var status = SecItemUpdate(attributes as CFDictionary, changes as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(attributes.merging(changes) { _, new in new } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw Failure.unavailable }
    }

    /// Native generation cannot use a guest, tab-only or hosted line.
    func retainedLine(for account: AccountBinding) throws -> LocalLine? {
        guard let data = try read("line:account:" + account.owner) else { return nil }
        let line = try JSONDecoder().decode(LocalLine.self, from: data)
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        return LetterOperation.eligible(line, now: now) ? line : nil
    }

    /// The web page can never choose a Keychain account or read push state.
    func line(_ args: [String: Any], scope: String, willChange: () throws -> Void) throws -> Any {
        let key = "line:" + scope
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        switch args["operation"] as? String {
        case "clear" where args.count == 1:
            try willChange()
            try write(nil, key: key)
            return true
        case "load" where args.count == 1:
            guard let data = try read(key) else { return NSNull() }
            guard let line = try? JSONDecoder().decode(LocalLine.self, from: data), line.valid(at: now) else {
                try willChange()
                try write(nil, key: key)
                return NSNull()
            }
            return try JSONSerialization.jsonObject(with: JSONEncoder().encode(line))
        case "save" where args.count == 2:
            guard let object = args["line"] as? [String: Any],
                  Set(object.keys).isSubset(of: ["credential", "provider", "model", "expiresAt",
                                                 "retention", "relayBase", "relayHost"]) else { return false }
            let data = try JSONSerialization.data(withJSONObject: object)
            let line = try JSONDecoder().decode(LocalLine.self, from: data)
            guard line.valid(at: now) else { return false }
            if let saved = try read(key), (try? JSONDecoder().decode(LocalLine.self, from: saved)) == line {
                return true
            }
            try willChange()
            try write(JSONEncoder().encode(line), key: key)
            return true
        default:
            return false
        }
    }
}
