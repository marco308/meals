import XCTest
@testable import Meals

/// Answers when the test says so: the handler can wait on a `Gate`, so a reply
/// can be held while the app moves on without it.
final class HeldProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: (@Sendable (URLRequest) async -> (Int, Data))?

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let handler = Self.handler else { return }
        Task {
            let (status, data) = await handler(request)
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    override func stopLoading() {}

    static func session() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [HeldProtocol.self]
        return URLSession(configuration: config)
    }
}

/// #348: a reply counts only for the account, and the search, that asked.
@MainActor
final class LateReplyTests: XCTestCase {
    private var directory: URL!
    private nonisolated static let userId = "8b2e6e38-6b3e-4f45-9a6e-4c0c2f2d1a11"
    private nonisolated static let planBody = Data(
        #"{"id": "1e4e9c1e-0a8e-4c60-9c2a-8e4e2b7d9c31", "label": "Old household", "status": "active", "meals": []}"#.utf8
    )

    private nonisolated static func recipes(_ titles: String...) -> Data {
        let rows = titles.map { #"{"id": "\#(UUID().uuidString)", "title": "\#($0)", "tags": []}"# }
        return Data("[\(rows.joined(separator: ","))]".utf8)
    }

    override func setUp() {
        super.setUp()
        directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    }

    override func tearDown() {
        HeldProtocol.handler = nil
        try? FileManager.default.removeItem(at: directory)
        super.tearDown()
    }

    private nonisolated static func client() -> APIClient {
        APIClient(baseURL: URL(string: "https://meals.example.com")!, token: "meals_t", session: HeldProtocol.session())
    }

    private func until(_ what: String, _ condition: () -> Bool, line: UInt = #line) async {
        for _ in 0..<2000 {
            if condition() { return }
            try? await Task.sleep(for: .milliseconds(5))
        }
        XCTFail("timed out waiting for \(what)", line: line)
    }

    // MARK: - After the account has gone

    func testAPlanThatArrivesAfterSigningOutIsDropped() async {
        let gate = Gate()
        HeldProtocol.handler = { request in
            await gate.wait()
            return request.url?.path() == "/plans/current" ? (200, Self.planBody) : (200, Data("[]".utf8))
        }
        let store = PlanStore(api: { Self.client() }, directory: directory)
        let refresh = Task { await store.refresh() }
        await until("the request", { gate.waiting == 1 })
        store.clearCache()
        XCTAssertFalse(store.isLoading)
        gate.open()
        await refresh.value

        XCTAssertNil(store.plan, "the old household's plan must not come back")
        XCTAssertNil(DiskCache<Plan>(directory: directory, filename: "plan-cache.json").load(), "nor be saved")
    }

    func testAFailureThatArrivesAfterSigningOutIsNotReported() async {
        let gate = Gate()
        HeldProtocol.handler = { _ in
            await gate.wait()
            return (500, Data())
        }
        let store = PlanStore(api: { Self.client() }, directory: directory)
        let refresh = Task { await store.refresh() }
        await until("the request", { gate.waiting == 1 })
        store.clearCache()
        gate.open()
        await refresh.value
        XCTAssertNil(store.errorMessage)
    }

    /// Adding a meal takes two requests. The account changing between them
    /// must not send the second one to the new household.
    func testAnActionDoesntCarryOnInTheNextAccount() async {
        let gate = Gate()
        let wrote = Flag()
        HeldProtocol.handler = { request in
            if request.httpMethod != "GET" { wrote.set() }
            await gate.wait()
            return (200, Self.planBody)
        }
        let store = PlanStore(api: { Self.client() }, directory: directory)
        let meal = Meal(id: UUID(), name: "Cottage pie", slot: nil, recipes: [], looseIngredients: [])
        let adding = Task { await store.addMeal(meal) }
        await until("the request", { gate.waiting == 1 })
        store.clearCache()
        gate.open()
        let added = await adding.value
        XCTAssertFalse(added)
        XCTAssertFalse(wrote.isSet)
        XCTAssertNil(store.plan)
        XCTAssertNil(store.errorMessage)
    }

    func testRecipesThatArriveAfterSigningOutAreDropped() async {
        let gate = Gate()
        HeldProtocol.handler = { _ in
            await gate.wait()
            return (200, Self.recipes("Old household's pie"))
        }
        let store = RecipeStore(api: { Self.client() }, directory: directory)
        let refresh = Task { await store.refresh() }
        let library = Task { await store.loadLibrary() }
        await until("the requests", { gate.waiting == 2 })
        store.clearCache()
        gate.open()
        await refresh.value
        await library.value
        XCTAssertEqual(store.recipes, [])
        XCTAssertEqual(store.library, [])
        XCTAssertNil(DiskCache<[RecipeSummary]>(directory: directory, filename: "recipe-library-cache.json").load())
    }

    func testSigningOutForgetsHistoryAndFilters() async {
        HeldProtocol.handler = { _ in
            (200, Data(#"[{"id": "1e4e9c1e-0a8e-4c60-9c2a-8e4e2b7d9c31", "label": "w/c 20 July", "status": "archived", "meal_count": 3, "created_at": "2026-07-20T10:00:00Z"}]"#.utf8))
        }
        let plans = PlanStore(api: { Self.client() }, directory: directory)
        await plans.loadHistory()
        XCTAssertEqual(plans.history.count, 1, plans.errorMessage ?? "")
        plans.clearCache()
        XCTAssertTrue(plans.history.isEmpty)

        let recipes = RecipeStore(api: { Self.client() }, directory: directory)
        recipes.query = RecipeQuery(search: "pie", sort: .mostCooked, tag: "their tag", under30: true)
        recipes.clearCache()
        XCTAssertEqual(recipes.query, RecipeQuery())
    }

    // MARK: - Searches

    func testASlowEarlierSearchDoesntReplaceANewerOne() async {
        let gate = Gate()
        HeldProtocol.handler = { request in
            if request.url?.query()?.contains("search=pie") == true { return (200, Self.recipes("Cottage pie")) }
            await gate.wait()
            return (200, Self.recipes("Pasta", "Cottage pie"))
        }
        let store = RecipeStore(api: { Self.client() }, directory: directory)
        store.query.search = "p"
        let slow = Task { await store.refresh() }
        await until("the first search", { gate.waiting == 1 })
        store.query.search = "pie"
        await store.refresh()
        gate.open()
        await slow.value
        XCTAssertEqual(store.recipes.map(\.title), ["Cottage pie"])
    }

    func testThePickerIgnoresTheRecipesTabsFilters() async {
        HeldProtocol.handler = { request in
            request.url?.query() == nil ? (200, Self.recipes("Pasta", "Pie")) : (200, Self.recipes("Pasta"))
        }
        let store = RecipeStore(api: { Self.client() }, directory: directory)
        store.query = RecipeQuery(search: "pas", tag: "quick", under30: true)
        await store.refresh()
        await store.loadLibrary()
        XCTAssertEqual(store.library.map(\.title), ["Pasta", "Pie"], "the meal editor sees every recipe")
        XCTAssertEqual(store.recipes.map(\.title), ["Pasta"], "and the tab keeps its own list")
    }

    // MARK: - A late 401

    /// Nobody is told about a cancelled delete, so the row has to come back:
    /// the recipe may well still be there.
    func testARecipeWhoseDeleteWasCancelledIsStillListed() async {
        HeldProtocol.handler = { request in
            request.httpMethod == "DELETE"
                ? (401, Data(#"{"detail": "invalid token"}"#.utf8)) : (200, Self.recipes("Cottage pie"))
        }
        let store = RecipeStore(
            api: {
                var client = Self.client()
                client.isCurrentToken = { _ in false }
                return client
            }, directory: directory
        )
        await store.refresh()
        let problem = await store.delete(id: store.recipes[0].id)
        XCTAssertNil(problem)
        XCTAssertEqual(store.recipes.map(\.title), ["Cottage pie"])
    }

    private func signedInServices() -> AppServices {
        let suite = "LateReplyTests-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        addTeardownBlock { UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite) }
        defaults.set("https://meals.example.com", forKey: "serverURL")
        let stored = StoredCredential.current(Credential(token: "meals_old", origin: "https://meals.example.com"))
        return AppServices(
            stored: .found(stored), credentials: MemoryCredentials(stored), defaults: defaults,
            directory: directory, urlSession: HeldProtocol.session()
        )
    }

    /// Changing the password revokes the old token. A sync that was already on
    /// its way with it is refused, which says nothing about the new one.
    func testA401ForAReplacedTokenDoesntSignOut() async throws {
        let gate = Gate()
        HeldProtocol.handler = { request in
            if request.url?.path() == "/auth/password" {
                return (200, Data(#"{"token": "meals_new", "token_type": "bearer", "user": {"id": "\#(Self.userId)", "email": "you@example.com", "display_name": "You", "created_at": "2026-07-25T20:00:00Z"}}"#.utf8))
            }
            await gate.wait()
            return (401, Data(#"{"detail": "invalid token"}"#.utf8))
        }
        let services = signedInServices()
        services.listStore.addAdhoc(name: "milk", quantity: nil, unit: nil)
        let sync = Task { await services.listStore.sync() }
        await until("the sync", { gate.waiting >= 1 })
        try await services.session.changePassword(current: "a-strong-password", new: "a-stronger-password")
        // Only the reply already on its way is let go: later ones, with the
        // new token, would be refused too by this stub.
        HeldProtocol.handler = { _ in (503, Data()) }
        gate.open()
        await sync.value

        XCTAssertEqual(services.session.token, "meals_new", "still signed in")
        XCTAssertEqual(services.listStore.pending.count, 1, "and the queued item is kept")
    }

    func testA401ForTheCurrentTokenStillSignsOut() async {
        HeldProtocol.handler = { _ in (401, Data(#"{"detail": "invalid token"}"#.utf8)) }
        let services = signedInServices()
        await services.listStore.sync()
        XCTAssertFalse(services.session.isAuthenticated)
    }
}

/// Set from the stub, read by the test.
private final class Flag: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false

    func set() { lock.withLock { value = true } }
    var isSet: Bool { lock.withLock { value } }
}
