import CryptoKit
import XCTest
@testable import Meals

/// Signing in through the server's identity provider (Q33, #286): the pieces
/// that don't need a browser.
@MainActor
final class SingleSignOnTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try APIClient.decoder().decode(type, from: Data(json.utf8))
    }

    // MARK: - The return address

    func testTheHandoffIsReadFromTheReturnAddress() throws {
        let url = try XCTUnwrap(URL(string: "yamp://sso/abc_DEF-123"))
        XCTAssertEqual(try SingleSignOn.handoff(from: url), "abc_DEF-123")
    }

    func testAnythingElseIsRefused() throws {
        for address in ["yamp://elsewhere/abc", "https://meals.example/sso/abc", "yamp://sso/", "other://sso/abc"] {
            let url = try XCTUnwrap(URL(string: address))
            XCTAssertThrowsError(try SingleSignOn.handoff(from: url), address)
        }
    }

    // MARK: - The secret that binds a trip

    /// The server compares the lowercase hex SHA-256 of what the app sends at
    /// the end with what it sent at the start.
    func testTheBindingSendsTheHashOfItsSecret() {
        let binding = SingleSignOn.Binding.make()
        XCTAssertEqual(binding.verifier.count, 64)
        let expected = SHA256.hash(data: Data(binding.verifier.utf8)).map { String(format: "%02x", $0) }.joined()
        XCTAssertEqual(binding.hash, expected)
        XCTAssertTrue(binding.hash.allSatisfy { "0123456789abcdef".contains($0) })
    }

    func testEveryTripHasItsOwnSecret() {
        XCTAssertNotEqual(SingleSignOn.Binding.make().verifier, SingleSignOn.Binding.make().verifier)
    }

    // MARK: - What the server publishes

    func testAnOlderServerOffersNoProvider() throws {
        let config = try decode(
            ClientConfig.self,
            #"{"api_version": "1.15.0", "min_ios_build": 0, "current_ios_build": 0, "upgrade_url": null}"#
        )
        XCTAssertNil(config.oidcEnabled)
        XCTAssertNil(config.oidcProviderName)
    }

    func testTheProviderIsNamedWhenOn() throws {
        let config = try decode(
            ClientConfig.self,
            #"{"api_version": "1.16.0", "min_ios_build": 0, "current_ios_build": 0, "upgrade_url": null, "oidc_enabled": true, "oidc_provider_name": "Marcus Lab"}"#
        )
        XCTAssertEqual(config.oidcEnabled, true)
        XCTAssertEqual(config.oidcProviderName, "Marcus Lab")
    }

    func testAnAccountConfirmsWithAPasswordUnlessTheServerSaysItHasNone() throws {
        let base = #""id": "6F9619FF-8B86-D011-B42D-00C04FC964FF", "email": "a@example.com", "display_name": "A""#
        let older = try decode(UserProfile.self, "{\(base)}")
        XCTAssertTrue(older.confirmsWithPassword)
        let withPassword = try decode(UserProfile.self, "{\(base), \"has_password\": true}")
        XCTAssertTrue(withPassword.confirmsWithPassword)
        let without = try decode(UserProfile.self, "{\(base), \"has_password\": false}")
        XCTAssertFalse(without.confirmsWithPassword)
    }

    func testACompletionDecodes() throws {
        let completion = try decode(
            OidcCompletion.self,
            #"{"intent": "signin", "token": "tok", "token_type": "bearer", "detail": null, "user": {"id": "6F9619FF-8B86-D011-B42D-00C04FC964FF", "email": "a@example.com", "display_name": "A", "has_password": false}}"#
        )
        XCTAssertEqual(completion.intent, "signin")
        XCTAssertEqual(completion.token, "tok")
        XCTAssertEqual(completion.user.hasPassword, false)
    }
}
