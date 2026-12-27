import Foundation
import Security

enum Keychain {
    // Bind the login to the server and owner, even if the preferences file changes.
    private static func query(_ source: Source) -> [String: Any] {
        let account = [source.id, source.location, source.ownerID ?? ""].joined(separator: "\n")
        return [kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: "io.github.4to4ka.TheProgressBar.reader",
                kSecAttrAccount as String: account]
    }

    static func save(_ token: String, for source: Source) throws {
        var item = query(source)
        item[kSecValueData as String] = Data(token.utf8)
        item[kSecAttrLabel as String] = "The Progress Bar — " + source.name
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else { throw FeedError.credentials }
    }

    static func load(_ source: Source) -> String? {
        var item = query(source)
        item[kSecReturnData as String] = true
        var value: CFTypeRef?
        guard SecItemCopyMatching(item as CFDictionary, &value) == errSecSuccess,
              let data = value as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func delete(_ source: Source) -> Bool {
        let status = SecItemDelete(query(source) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}
