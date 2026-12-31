import XCTest
@testable import Meals

/// #353: iOS can start the app before the phone has been unlocked, when the
/// keychain won't answer. That isn't being signed out, and treating it as such
/// cleared the caches and set the shopping list's queue aside.
@MainActor
final class AppLaunchTests: XCTestCase {
    private var directory: URL!
    private let server = "https://meals.example.com"
    private let queued = PendingOp.addAdhoc(id: UUID(), name: "milk", quantity: nil, unit: nil)

    override func setUp() {
        super.setUp()
        directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    override func tearDown() {
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: queueURL.path())
        try? FileManager.default.removeItem(at: directory)
        super.tearDown()
    }

    private var queueURL: URL { directory.appending(path: "pending-ops.json") }

    /// A plan, and a queue from before owners were recorded: the one a
    /// mistaken sign-out would throw away for good.
    private func leaveDataOnThePhone() throws {
        DiskCache<Plan>(directory: directory, filename: "plan-cache.json")
            .save(Plan(id: UUID(), label: "w/c 20 July", status: "active", meals: []))
        try JSONEncoder().encode([queued]).write(to: queueURL)
    }

    private func makeLaunch(_ credentials: MemoryCredentials) -> AppLaunch {
        let suite = "AppLaunchTests-\(UUID().uuidString)"
        addTeardownBlock { UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite) }
        let server = self.server
        return AppLaunch(credentials: credentials, directory: directory) { stored, credentials, directory in
            let defaults = UserDefaults(suiteName: suite)!
            defaults.set(server, forKey: "serverURL")
            let config = URLSessionConfiguration.ephemeral
            config.protocolClasses = [AlwaysOfflineProtocol.self]
            return AppServices(
                stored: stored, credentials: credentials, defaults: defaults, directory: directory,
                urlSession: URLSession(configuration: config)
            )
        }
    }

    func testALockedKeychainIsNotASignOut() throws {
        try leaveDataOnThePhone()
        let before = try Data(contentsOf: queueURL)
        let saved = StoredCredential.current(Credential(token: "meals_t", origin: server))
        let credentials = MemoryCredentials(saved)
        credentials.locked = true

        let launch = makeLaunch(credentials)
        XCTAssertNil(launch.services, "nothing that could write to the phone exists yet")
        XCTAssertEqual(credentials.stored, saved)
        XCTAssertEqual(try Data(contentsOf: queueURL), before, "the queue and its owner are untouched")

        credentials.locked = false
        launch.open()
        let services = try XCTUnwrap(launch.services)
        XCTAssertTrue(services.session.isAuthenticated)
        XCTAssertEqual(services.planStore.plan?.label, "w/c 20 July")
        XCTAssertEqual(services.listStore.pending, [queued])
    }

    func testAQueueThatCantBeReadYetIsNotAnEmptyOne() throws {
        try leaveDataOnThePhone()
        try FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: queueURL.path())
        try XCTSkipIf((try? Data(contentsOf: queueURL)) != nil, "this machine ignores file permissions")
        let launch = makeLaunch(MemoryCredentials(.current(Credential(token: "meals_t", origin: server))))
        XCTAssertNil(launch.services)

        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: queueURL.path())
        launch.open()
        XCTAssertEqual(launch.services?.listStore.pending, [queued])
    }

    func testNoCredentialOpensSignedOut() {
        let launch = makeLaunch(MemoryCredentials())
        XCTAssertEqual(launch.services?.session.isAuthenticated, false)
    }

    func testSigningInAgainIsAWayPastAKeychainThatNeverAnswers() {
        let credentials = MemoryCredentials()
        credentials.locked = true
        let launch = makeLaunch(credentials)
        XCTAssertNil(launch.services)
        launch.openSignedOut()
        XCTAssertEqual(launch.services?.session.isAuthenticated, false)
    }

    func testOnlyNotFoundMeansNothingIsSaved() throws {
        XCTAssertEqual(KeychainStore.lookup(status: errSecItemNotFound, data: nil), .missing)
        XCTAssertEqual(KeychainStore.lookup(status: errSecInteractionNotAllowed, data: nil), .unavailable)
        XCTAssertEqual(KeychainStore.lookup(status: errSecNotAvailable, data: nil), .unavailable)
        let credential = Credential(token: "meals_t", origin: server)
        XCTAssertEqual(
            KeychainStore.lookup(status: errSecSuccess, data: try JSONEncoder().encode(credential)),
            .found(.current(credential))
        )
        XCTAssertEqual(
            KeychainStore.lookup(status: errSecSuccess, data: Data("meals_old".utf8)), .found(.legacy(token: "meals_old"))
        )
    }
}
