import AuthenticationServices
import CryptoKit
import Foundation
import UIKit

/// A trip to the server's identity provider and back (decision Q33, #286).
///
/// The provider's page runs in an `ASWebAuthenticationSession`: a real browser
/// the app can't read, never a web view, so a password typed there is the
/// provider's business alone. That browser shares no cookies with the app's
/// `URLSession`, so the trip can't be bound the way the web app's is. Instead
/// the app makes a secret, sends its SHA-256 when the trip starts and the
/// secret itself when it finishes: only the app that started a trip can finish
/// it. The server sends the browser back to `yamp://sso/<handoff>`, which the
/// session catches. The scheme is deliberately not registered in Info.plist,
/// so nothing outside this session can deliver one to the app.
@MainActor
enum SingleSignOn {
    nonisolated static let callbackScheme = "yamp"

    /// The secret one trip is bound with.
    struct Binding {
        let verifier: String
        var hash: String {
            SHA256.hash(data: Data(verifier.utf8)).map { String(format: "%02x", $0) }.joined()
        }

        static func make() -> Binding {
            var bytes = [UInt8](repeating: 0, count: 32)
            let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
            precondition(status == errSecSuccess, "no randomness for a sign-in secret")
            return Binding(verifier: bytes.map { String(format: "%02x", $0) }.joined())
        }
    }

    enum Failure: LocalizedError {
        case cancelled
        case unreadableReturn

        var errorDescription: String? {
            switch self {
            case .cancelled: "Signing in was cancelled, so nothing happened."
            case .unreadableReturn: "The sign-in came back in a form this app doesn't understand. Try again."
            }
        }
    }

    /// Open `authorizationURL` and wait for the provider to send the browser
    /// back. Returns the handoff the server put in the return address.
    static func run(_ authorizationURL: URL) async throws -> String {
        let callback: URL = try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(
                url: authorizationURL, callback: .customScheme(callbackScheme)
            ) { url, error in
                if let url {
                    continuation.resume(returning: url)
                } else if let error = error as? ASWebAuthenticationSessionError, error.code == .canceledLogin {
                    continuation.resume(throwing: Failure.cancelled)
                } else {
                    continuation.resume(throwing: error ?? Failure.unreadableReturn)
                }
            }
            // Not ephemeral: someone already signed in at the provider (in
            // Safari, for the server's other apps) shouldn't have to again, and
            // a re-authentication asks the provider for a fresh login itself.
            session.prefersEphemeralWebBrowserSession = false
            session.presentationContextProvider = PresentationAnchor.shared
            if !session.start() {
                continuation.resume(throwing: Failure.unreadableReturn)
            }
        }
        return try handoff(from: callback)
    }

    /// `yamp://sso/<handoff>` → `<handoff>`.
    nonisolated static func handoff(from url: URL) throws -> String {
        guard url.scheme == callbackScheme, url.host() == "sso" else { throw Failure.unreadableReturn }
        let handoff = url.path().trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard !handoff.isEmpty, handoff.count <= 128 else { throw Failure.unreadableReturn }
        return handoff
    }
}

/// The window the provider's sheet is presented over.
private final class PresentationAnchor: NSObject, ASWebAuthenticationPresentationContextProviding {
    static let shared = PresentationAnchor()

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        MainActor.assumeIsolated {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
            return scene?.keyWindow ?? scene?.windows.first ?? ASPresentationAnchor()
        }
    }
}
