import XCTest
@testable import Meals

/// Issue #33: the plan and the recipe library are read constantly in exactly
/// the places the shopping list is — the supermarket, and a kitchen with the
/// worst signal in the house. A cold launch offline used to show an empty app.
///
/// A URLProtocol that always fails stands in for "no signal".
final class AlwaysOfflineProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    }
    override func stopLoading() {}
}

/// Fails every request with whatever URLSession error the test names.
final class BrokenTransportProtocol: URLProtocol {
    nonisolated(unsafe) static var code = URLError.Code.timedOut

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        client?.urlProtocol(self, didFailWithError: URLError(Self.code))
    }
    override func stopLoading() {}

    static func client() -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [BrokenTransportProtocol.self]
        return APIClient(
            baseURL: URL(string: "https://meals.home.example")!, token: "meals_test-token",
            session: URLSession(configuration: config)
        )
    }
}

/// #353: "You're offline" was the answer to every failure to connect, a bad
/// certificate and a cancelled request included.
@MainActor
final class ConnectionErrorTests: XCTestCase {
    private var directory: URL!

    override func setUp() {
        super.setUp()
        directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    }

    override func tearDown() {
        try? FileManager.default.removeItem(at: directory)
        super.tearDown()
    }

    private func failure(_ code: URLError.Code) async -> (any Error)? {
        BrokenTransportProtocol.code = code
        do {
            _ = try await BrokenTransportProtocol.client().fetchAisles()
            return nil
        } catch {
            return error
        }
    }

    func testNoConnectionIsOffline() async {
        for code in [URLError.Code.notConnectedToInternet, .networkConnectionLost, .dataNotAllowed,
                     .internationalRoamingOff, .callIsActive] {
            let error = await failure(code)
            XCTAssertEqual(error as? APIError, .offline, "\(code)")
        }
    }

    func testAServerThatCantBeReachedSaysWhichAndWhy() async {
        let expected: [(URLError.Code, String)] = [
            (.cannotFindHost, "Can't find meals.home.example"),
            (.dnsLookupFailed, "Can't find meals.home.example"),
            (.cannotConnectToHost, "Can't connect to meals.home.example"),
            (.timedOut, "No answer from meals.home.example"),
            (.serverCertificateUntrusted, "certificate"),
            (.serverCertificateHasUnknownRoot, "certificate"),
            (.serverCertificateHasBadDate, "out of date"),
            (.serverCertificateNotYetValid, "out of date"),
            (.secureConnectionFailed, "secure connection"),
            (.appTransportSecurityRequiresSecureConnection, "https"),
        ]
        for (code, words) in expected {
            let error = await failure(code) as? APIError
            let message = error?.localizedDescription ?? ""
            XCTAssertTrue(message.contains(words), "\(code): \(message)")
            XCTAssertFalse(message.localizedCaseInsensitiveContains("offline"), "\(code): \(message)")
            XCTAssertEqual(error?.isConnectivity, true, "\(code): a saved copy still stands in")
        }
    }

    /// Q11: none of these is the API turning an op down.
    func testNoConnectionErrorDropsAQueuedOp() async {
        for code in [URLError.Code.cannotFindHost, .serverCertificateUntrusted, .timedOut, .cancelled,
                     .badServerResponse, .notConnectedToInternet] {
            guard let error = await failure(code) else { return XCTFail("\(code) didn't fail") }
            XCTAssertEqual(
                ShoppingListStore.verdict(for: error), .retryLater(offline: code == .notConnectedToInternet), "\(code)"
            )
        }
    }

    func testACancelledRequestIsACancellation() async {
        let error = await failure(.cancelled)
        XCTAssertTrue(error is CancellationError, "\(String(describing: error))")
    }

    func testLeavingAScreenShowsNoErrorAndDoesntLookOffline() async {
        BrokenTransportProtocol.code = .cancelled
        let plans = PlanStore(api: { BrokenTransportProtocol.client() }, directory: directory)
        await plans.refresh()
        await plans.loadMealLibrary()
        await plans.loadHistory()
        XCTAssertNil(plans.errorMessage)
        XCTAssertFalse(plans.isOffline)

        let recipes = RecipeStore(api: { BrokenTransportProtocol.client() }, directory: directory)
        await recipes.refresh()
        XCTAssertNil(recipes.errorMessage)
        XCTAssertFalse(recipes.isOffline)
    }

    func testABadCertificateStillServesTheSavedPlan() async {
        DiskCache<Plan>(directory: directory, filename: "plan-cache.json")
            .save(Plan(id: UUID(), label: "w/c 20 July", status: "active", meals: []))
        BrokenTransportProtocol.code = .serverCertificateUntrusted
        let store = PlanStore(api: { BrokenTransportProtocol.client() }, directory: directory)
        await store.refresh()
        XCTAssertEqual(store.plan?.label, "w/c 20 July")
        XCTAssertTrue(store.isOffline, "marked as a saved copy")
        XCTAssertNil(store.errorMessage)
    }

    func testWithNothingSavedThePlanSaysWhatIsWrong() async {
        BrokenTransportProtocol.code = .serverCertificateUntrusted
        let store = PlanStore(api: { BrokenTransportProtocol.client() }, directory: directory)
        await store.refresh()
        XCTAssertTrue(store.errorMessage?.contains("certificate") == true, store.errorMessage ?? "nil")
    }
}

@MainActor
final class OfflineCacheTests: XCTestCase {
    private var directory: URL!

    override func setUp() {
        super.setUp()
        directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    }

    override func tearDown() {
        try? FileManager.default.removeItem(at: directory)
        super.tearDown()
    }

    private func offlineClient() -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [AlwaysOfflineProtocol.self]
        return APIClient(
            baseURL: URL(string: "http://testserver")!,
            token: "meals_test-token",
            session: URLSession(configuration: config)
        )
    }

    func testDiskCacheRoundTripsAndClears() {
        let cache = DiskCache<[String]>(directory: directory, filename: "things.json")
        XCTAssertNil(cache.load())
        cache.save(["a", "b"])
        XCTAssertEqual(cache.load(), ["a", "b"])
        cache.clear()
        XCTAssertNil(cache.load())
    }

    func testPlanStoreServesTheCachedPlanWhenOffline() async {
        let plan = Plan(
            id: UUID(), label: "w/c 20 July", status: "active", meals: []
        )
        DiskCache<Plan>(directory: directory, filename: "plan-cache.json").save(plan)

        let store = PlanStore(api: { self.offlineClient() }, directory: directory)
        XCTAssertEqual(store.plan?.label, "w/c 20 July", "cold launch reads the cache before any request")

        await store.refresh()
        XCTAssertEqual(store.plan?.label, "w/c 20 July", "a failed refresh must not blank the plan")
        XCTAssertTrue(store.isOffline)
        XCTAssertNil(store.errorMessage, "a usable cached plan isn't an error to report")
    }

    func testPlanStoreSaysSoWhenThereIsNothingCached() async {
        let store = PlanStore(api: { self.offlineClient() }, directory: directory)
        await store.refresh()
        XCTAssertTrue(store.isOffline)
        XCTAssertNotNil(store.errorMessage)
        XCTAssertFalse(
            store.errorMessage!.contains("sync"),
            "only the shopping list has a queue — nothing here can promise a sync"
        )
    }

    func testRecipeStoreKeepsTheLibraryAndKnowsItIsStale() async {
        let recipes = [
            RecipeSummary(
                id: UUID(), title: "Cottage Pie", sourceUrl: nil, servings: 4,
                prepMinutes: nil, cookMinutes: nil, tags: []
            )
        ]
        DiskCache<[RecipeSummary]>(directory: directory, filename: "recipe-library-cache.json").save(recipes)

        let store = RecipeStore(api: { self.offlineClient() }, directory: directory)
        XCTAssertEqual(store.recipes.count, 1)

        await store.refresh()
        XCTAssertEqual(store.recipes.count, 1, "'No recipes yet' must never mean 'the fetch failed'")
        XCTAssertTrue(store.isOffline)
    }

    func testRecipeDetailIsReadableOfflineOnceSeen() async throws {
        let id = UUID()
        let recipe = Recipe(
            id: id, title: "Cottage Pie", sourceUrl: nil, servings: 4, prepMinutes: nil,
            cookMinutes: nil, imageUrl: nil, instructions: "Peel the potatoes.", tags: [],
            parseSource: "jsonld", edited: false, ingredients: []
        )
        DiskCache<[UUID: Recipe]>(directory: directory, filename: "recipe-detail-cache.json").save([id: recipe])

        let store = RecipeStore(api: { self.offlineClient() }, directory: directory)
        let loaded = try await store.detail(id: id)
        XCTAssertEqual(loaded.instructions, "Peel the potatoes.", "the method is the thing you need in the kitchen")
        XCTAssertTrue(store.isOffline)
    }

    func testUnseenRecipeOfflineStillThrows() async {
        let store = RecipeStore(api: { self.offlineClient() }, directory: directory)
        do {
            _ = try await store.detail(id: UUID())
            XCTFail("a recipe never opened online has nothing to fall back to")
        } catch {
            XCTAssertEqual(error as? APIError, .offline)
        }
    }

    func testClearCacheWipesDiskSoAStalePlanCannotOutliveTheSession() async {
        let plan = Plan(id: UUID(), label: "w/c 20 July", status: "active", meals: [])
        DiskCache<Plan>(directory: directory, filename: "plan-cache.json").save(plan)

        let store = PlanStore(api: { self.offlineClient() }, directory: directory)
        store.clearCache()
        XCTAssertNil(store.plan)

        let afterLogout = PlanStore(api: { self.offlineClient() }, directory: directory)
        XCTAssertNil(afterLogout.plan, "logging out must not leave the last household's plan on disk")
    }
}
