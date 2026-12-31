import Foundation
import Security

/// The session token and the server that issued it. The token is only ever
/// sent back to that server (`Session.token`), because the keychain outlives
/// deleting the app and the server field doesn't.
struct Credential: Codable, Equatable, Sendable {
    let token: String
    /// `Session.origin(of:)` of the server the token came from.
    let origin: String
}

enum StoredCredential: Equatable, Sendable {
    case current(Credential)
    /// A bare token, saved by a build that didn't record where it came from.
    case legacy(token: String)
}

/// What the keychain answered. "Nothing there" and "can't say" are different
/// answers: only the first means signed out (#353).
enum CredentialLookup: Equatable, Sendable {
    case found(StoredCredential)
    case missing
    /// Locked, or failing. There may well be a credential; ask again later.
    case unavailable
}

/// Where the credential lives. The keychain in the app; memory in tests, so a
/// test run never touches (or signs out) the simulator's real session.
protocol CredentialStore: Sendable {
    func load() -> CredentialLookup
    func save(_ credential: Credential)
    func delete()
}

/// Minimal keychain wrapper for the credential, the one secret the app holds.
/// Falls back to deleting on overwrite for simplicity.
struct KeychainStore: CredentialStore {
    private static let service = "com.marcuslab.meals"
    private static let account = "auth-token"

    func save(_ credential: Credential) {
        guard let data = try? JSONEncoder().encode(credential) else { return }
        delete()
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Self.service,
            kSecAttrAccount as String: Self.account,
            kSecValueData as String: data,
            // Readable once the phone has been unlocked since boot (the
            // widget and background refresh need that much), and never
            // leaves this device: with no class set the token rode along in
            // encrypted backups and device-to-device migration (#261). An
            // item saved before this rule keeps its old class until the next
            // sign-in, which rewrites it.
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        SecItemAdd(query as CFDictionary, nil)
    }

    /// The same item older builds wrote a bare token into, so an update finds
    /// it: JSON for anything saved since, the raw token for anything before.
    func load() -> CredentialLookup {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Self.service,
            kSecAttrAccount as String: Self.account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        return Self.lookup(status: status, data: result as? Data)
    }

    static func lookup(status: OSStatus, data: Data?) -> CredentialLookup {
        switch status {
        case errSecSuccess:
            guard let data else { return .missing }
            if let credential = try? JSONDecoder().decode(Credential.self, from: data) {
                return .found(.current(credential))
            }
            return String(data: data, encoding: .utf8).map { .found(.legacy(token: $0)) } ?? .missing
        // An unsigned build has no keychain at all, so nothing was ever saved.
        case errSecItemNotFound, errSecMissingEntitlement:
            return .missing
        // `errSecInteractionNotAllowed` is the locked phone.
        default:
            return .unavailable
        }
    }

    func delete() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Self.service,
            kSecAttrAccount as String: Self.account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}
