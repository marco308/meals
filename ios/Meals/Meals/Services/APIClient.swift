import Foundation

enum APIError: LocalizedError, Equatable {
    case server(status: Int, detail: String)
    case unauthorized(detail: String)
    case upgradeRequired(detail: String)
    /// No connection: the phone itself couldn't get a request out.
    case offline
    /// The phone has a connection and this server couldn't be reached over
    /// it: a name that doesn't resolve, a refused connection, a certificate
    /// iOS won't accept. Somebody setting up their own server needs to be told
    /// which (#353). Cached copies stand in for it exactly as they do for
    /// `.offline` (`isConnectivity`), and the shopping list keeps its queue.
    case unreachable(reason: String)
    case invalidURL

    var errorDescription: String? {
        switch self {
        case .server(_, let detail): detail
        case .unauthorized(let detail): detail
        case .upgradeRequired(let detail): detail
        // Deliberately says nothing about saving or syncing: only the shopping
        // list has a queue that can keep that promise (Q11), and this error is
        // raised on every path (#33).
        case .offline: "You're offline."
        case .unreachable(let reason): reason
        case .invalidURL: "That server address can't be used. It should look like https://meals.example.com."
        }
    }

    /// The server's own words when the API itself turned the request down:
    /// a status that means "not this, not ever" from this API (bad request,
    /// forbidden, no such thing, conflict, gone, unprocessable) *and* a
    /// `{"detail": …}` body. The status alone isn't enough. A proxy's 403
    /// page, or Traefik's 404 while a deploy rolls over, carry the same
    /// numbers and say nothing about the request, and the offline queue drops
    /// what it's refused (Q11).
    var refusal: String? {
        guard case .server(let status, let detail) = self,
              [400, 403, 404, 409, 410, 422].contains(status),
              detail != APIClient.unexplainedDetail(status: status)
        else { return nil }
        return detail
    }
}

/// How this build introduces itself to the API: `X-Meals-Client: ios/0.1 (2)`.
/// The server compares the build number against the oldest one it still speaks
/// to and answers 426 below that — see backend `app/client_gate.py`.
enum ClientIdentity {
    static let headerName = "X-Meals-Client"

    static func headerValue(version: String, build: String) -> String {
        "ios/\(version) (\(build))"
    }

    static let current = headerValue(version: shortVersion, build: buildString)

    static var buildNumber: Int { Int(buildString) ?? 0 }

    /// "1.0 (16)" — what Settings shows and what a bug report needs to be useful.
    static var displayVersion: String { "\(shortVersion) (\(buildString))" }

    static var shortVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0"
    }

    private static var buildString: String {
        Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "0"
    }
}

extension Notification.Name {
    /// Posted when the server refuses this build (426). Session listens, so a
    /// mid-session deploy that raises the floor is caught wherever it lands,
    /// not just at launch.
    static let mealsUpgradeRequired = Notification.Name("MealsUpgradeRequired")
}

/// Thin async client for the Meals API. The backend's errors are written to
/// be shown verbatim ({"detail": "..."}), so this surfaces them as-is.
struct APIClient: Sendable {
    /// nil when the configured address isn't a usable server: every request
    /// then fails with `.invalidURL`, rather than going to some other host.
    var baseURL: URL?
    var token: String?
    var session: URLSession = .shared
    /// Whether a token is still the one the app is signed in with. A 401 to a
    /// request sent with one that no longer is (the password was changed, or
    /// somebody else signed in, while it was in flight) says nothing about the
    /// session there is now, so it is a `CancellationError` rather than
    /// something that could sign it out (#348).
    var isCurrentToken: (@MainActor @Sendable (String) -> Bool)?

    static func decoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func request(
        _ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil,
        contentType: String = "application/json"
    ) throws -> URLRequest {
        guard let baseURL else { throw APIError.invalidURL }
        var components = URLComponents(url: baseURL.appending(path: path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { components.queryItems = query }
        var request = URLRequest(url: components.url!)
        request.httpMethod = method
        request.httpBody = body
        request.setValue(contentType, forHTTPHeaderField: "Content-Type")
        request.setValue(ClientIdentity.current, forHTTPHeaderField: ClientIdentity.headerName)
        if let token {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    func send<Response: Decodable>(
        _ method: String,
        _ path: String,
        query: [URLQueryItem] = [],
        json: [String: Any?]? = nil,
        as type: Response.Type
    ) async throws -> Response {
        let data = try await raw(method, path, query: query, json: json)
        return try Self.decoder().decode(Response.self, from: data)
    }

    @discardableResult
    func raw(_ method: String, _ path: String, query: [URLQueryItem] = [], json: [String: Any?]? = nil) async throws -> Data {
        var body: Data?
        if let json {
            let cleaned = json.compactMapValues { $0 }
            body = try JSONSerialization.data(withJSONObject: cleaned)
        }
        let urlRequest = try request(method, path, query: query, body: body)
        return try await perform(urlRequest)
    }

    private func perform(_ urlRequest: URLRequest) async throws -> Data {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            // A screen that was left, not a problem with the connection.
            if error is CancellationError || (error as? URLError)?.code == .cancelled {
                throw CancellationError()
            }
            throw Self.transportError(error, host: urlRequest.url?.host(percentEncoded: false))
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status < 400 else {
            let detail = Self.errorDetail(from: data) ?? Self.unexplainedDetail(status: status)
            switch status {
            case 401:
                if let token, let isCurrentToken, await !isCurrentToken(token) { throw CancellationError() }
                throw APIError.unauthorized(detail: detail)
            case 426:
                NotificationCenter.default.post(
                    name: .mealsUpgradeRequired,
                    object: nil,
                    userInfo: ["detail": detail, "upgradeUrl": Self.upgradeURL(from: data) as Any]
                )
                throw APIError.upgradeRequired(detail: detail)
            default:
                throw APIError.server(status: status, detail: detail)
            }
        }
        return data
    }

    /// What a request that got no reply at all means. Only codes that say the
    /// phone has no usable connection are `.offline`; everything else names
    /// this server and what to check. A timeout is one of those: a wrong
    /// address on the local network times out, and "You're offline" would send
    /// its owner looking in the wrong place.
    static func transportError(_ error: any Error, host: String?) -> APIError {
        let server = host ?? "the server"
        guard let error = error as? URLError else { return .unreachable(reason: error.localizedDescription) }
        switch error.code {
        case .notConnectedToInternet, .networkConnectionLost, .dataNotAllowed, .internationalRoamingOff, .callIsActive:
            return .offline
        case .timedOut:
            return .unreachable(
                reason: "No answer from \(server) in time. Check your signal, and that the server is running."
            )
        case .cannotFindHost, .dnsLookupFailed:
            return .unreachable(
                reason: "Can't find \(server). Check the server address, and that this network can look it up."
            )
        case .cannotConnectToHost:
            return .unreachable(
                reason: "Can't connect to \(server). Check that the server is running, and the port if its address has one."
            )
        case .serverCertificateHasBadDate, .serverCertificateNotYetValid:
            return .unreachable(
                reason: "The certificate for \(server) is out of date, or this phone's clock is wrong."
            )
        case .serverCertificateUntrusted, .serverCertificateHasUnknownRoot:
            return .unreachable(
                reason: "This phone doesn't trust the certificate for \(server). It has to match that name and "
                    + "come from an authority the phone trusts."
            )
        case .secureConnectionFailed:
            return .unreachable(
                reason: "Couldn't make a secure connection to \(server). Check its certificate, and that it "
                    + "serves https on that port."
            )
        case .appTransportSecurityRequiresSecureConnection:
            return .unreachable(
                reason: "iOS only allows http to a server on your own network. Use an https address for \(server)."
            )
        default:
            return .unreachable(reason: error.localizedDescription)
        }
    }

    /// What an error says when its body isn't the API's `{"detail": …}`: a
    /// gateway's page, a proxy's, a captive portal's.
    static func unexplainedDetail(status: Int) -> String {
        "Request failed (\(status))"
    }

    /// FastAPI errors are {"detail": "text"} or, for validation, a list of
    /// {"msg": ...} entries. Both become a readable sentence.
    static func errorDetail(from data: Data) -> String? {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let text = object["detail"] as? String { return text }
        if let entries = object["detail"] as? [[String: Any]] {
            let messages = entries.compactMap { $0["msg"] as? String }
            if !messages.isEmpty { return messages.joined(separator: "\n") }
        }
        return nil
    }

    /// The 426 body carries where to get the new build, when the deployment
    /// knows. Absent on a homelab server that isn't shipping through the store.
    static func upgradeURL(from data: Data) -> String? {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return object["upgrade_url"] as? String
    }
}

/// Library ordering (issue #13). `title` is the API default and is left out of
/// the query so old backends keep working.
enum RecipeSort: String, CaseIterable, Sendable {
    case title
    case mostCooked = "most_cooked"
    case leastRecentlyCooked = "least_recently_cooked"

    var label: String {
        switch self {
        case .title: "A–Z"
        case .mostCooked: "Most cooked"
        case .leastRecentlyCooked: "Not had in a while"
        }
    }
}

/// Catalogue ordering for `GET /ingredients`. `name` is the API default and
/// is left out of the query so old backends keep working. `aisle` follows the
/// active supermarket's walk — the same order the shopping list uses.
enum IngredientSort: String, CaseIterable, Sendable {
    case name
    case aisle
    case valueTier = "value_tier"

    var label: String {
        switch self {
        case .name: "A–Z"
        case .aisle: "By aisle"
        case .valueTier: "By verdict"
        }
    }
}

// MARK: - Endpoint helpers

extension APIClient {
    /// Unauthenticated, and never gated by the server's own client check —
    /// safe to call before login and from a blocked build.
    func clientConfig() async throws -> ClientConfig {
        try await send("GET", "/client-config", as: ClientConfig.self)
    }

    func login(email: String, password: String) async throws -> AuthResponse {
        try await send("POST", "/auth/login", json: ["email": email, "password": password], as: AuthResponse.self)
    }

    /// `inviteCode` nil (or empty) creates a household of your own; supplying one
    /// joins the household that issued it. `householdName` names the new
    /// household and is ignored by the server when a code is sent, because then
    /// you are joining one that already has a name. `raw` strips nil values, so
    /// an omitted code never reaches the wire.
    func register(
        email: String,
        password: String,
        displayName: String,
        inviteCode: String? = nil,
        householdName: String? = nil
    ) async throws -> AuthResponse {
        let joining = inviteCode?.isEmpty == false
        return try await send(
            "POST", "/auth/register",
            json: [
                "email": email,
                "password": password,
                "display_name": displayName,
                "invite_code": joining ? inviteCode : nil,
                "household_name": joining ? nil : (householdName?.isEmpty == false ? householdName : nil),
            ],
            as: AuthResponse.self
        )
    }

    /// Returns a fresh session token: the server revokes every existing one.
    /// `currentPassword` nil sets a first password for an account made through
    /// the identity provider, which needs a session minutes old instead.
    func changePassword(currentPassword: String?, newPassword: String) async throws -> AuthResponse {
        try await send(
            "POST", "/auth/password",
            json: ["current_password": currentPassword, "new_password": newPassword],
            as: AuthResponse.self
        )
    }

    func me() async throws -> UserProfile {
        try await send("GET", "/auth/me", as: UserProfile.self)
    }

    /// Mint a single-use code admitting one more person to this household.
    /// Anyone holding it gets everything the household has — there are no roles
    /// inside one — so the UI must present it like a password, not a link.
    func createInvite(expiresInDays: Int = 7) async throws -> InviteCreated {
        try await send("POST", "/auth/invites", json: ["expires_in_days": expiresInDays], as: InviteCreated.self)
    }

    /// Ask the server to email a reset code. Always succeeds if the server can
    /// send mail at all — it deliberately doesn't say whether the address has an
    /// account, so the app must not imply that it does either.
    func requestPasswordReset(email: String) async throws {
        try await raw("POST", "/auth/password-reset", json: ["email": email])
    }

    /// Redeem a reset code. Returns a fresh session, so the user lands logged in.
    func confirmPasswordReset(code: String, newPassword: String) async throws -> AuthResponse {
        try await send(
            "POST", "/auth/password/reset-confirm",
            json: ["code": code, "new_password": newPassword],
            as: AuthResponse.self
        )
    }

    /// Permanently delete the signed-in account. `household_deleted` reports
    /// whether the household's shared data went too, which it does when this
    /// was the last member.
    @discardableResult
    /// `password` nil for an account with none, which confirms with a fresh
    /// sign-in at the identity provider instead (the session must be minutes old).
    func deleteAccount(password: String?) async throws -> AccountDeleted {
        try await send("DELETE", "/auth/me", json: ["password": password], as: AccountDeleted.self)
    }

    // MARK: - Signing in through the identity provider (Q33, #286)

    /// Start a sign-in (or a first sign-up) at the identity provider. The app
    /// binds the trip with a secret only it holds: this sends its hash, and
    /// `oidcComplete` the secret. The invite code and household name mean what
    /// they mean to `register`, and only count for somebody's first visit.
    func oidcStart(verifierHash: String, inviteCode: String?, householdName: String?) async throws -> OidcRedirect {
        let code = inviteCode?.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = householdName?.trimmingCharacters(in: .whitespacesAndNewlines)
        return try await send(
            "POST",
            "/auth/oidc/start",
            json: [
                "client": "ios",
                "app_verifier_hash": verifierHash,
                "invite_code": code?.isEmpty == false ? code : nil,
                "household_name": name?.isEmpty == false ? name : nil,
            ],
            as: OidcRedirect.self
        )
    }

    /// Sign in at the provider again, so the session that comes back can
    /// confirm what a password would.
    func oidcReauth(verifierHash: String) async throws -> OidcRedirect {
        try await send(
            "POST", "/auth/oidc/reauth", json: ["client": "ios", "app_verifier_hash": verifierHash],
            as: OidcRedirect.self
        )
    }

    /// Trade what the provider's return carried for the outcome.
    func oidcComplete(handoff: String, verifier: String) async throws -> OidcCompletion {
        try await send(
            "POST", "/auth/oidc/complete", json: ["handoff": handoff, "app_verifier": verifier],
            as: OidcCompletion.self
        )
    }

    /// The household and everyone in it. Readable by any member — who else is
    /// in the house is not the lead's private business (Q23).
    func household() async throws -> Household {
        try await send("GET", "/auth/household", as: Household.self)
    }

    /// Rename the household, hand the lead to another member, or both. The
    /// lead's to do; anyone else gets a 403 saying whose it is.
    func updateHousehold(name: String? = nil, leadUserId: UUID? = nil) async throws -> Household {
        try await send(
            "PATCH", "/auth/household",
            json: [
                "name": name,
                "lead_user_id": leadUserId.map { $0.uuidString.lowercased() },
            ],
            as: Household.self
        )
    }

    /// Remove someone from the household, or pass your own id to leave it.
    /// Removing anyone else is the lead's; leaving is everyone's own (Q23).
    /// Nobody is deleted: they land in an empty household of their own, keeping
    /// their account and every token on it.
    @discardableResult
    func removeMember(id: UUID) async throws -> MemberRemoved {
        try await send(
            "DELETE", "/auth/household/members/\(id.uuidString.lowercased())", as: MemberRemoved.self
        )
    }

    /// Join another household with a code, while already signed in. `force`
    /// answers the 409 you get when your current household is yours alone and
    /// holds recipes nobody else could ever reach again. `password` is needed
    /// whenever you are that household's only member, because leaving deletes
    /// it: the same confirmation deleting the account asks for. A nil one is
    /// left out of the request.
    func redeemInvite(code: String, force: Bool = false, password: String? = nil) async throws -> UserProfile {
        try await send(
            "POST", "/auth/invites/redeem",
            json: ["code": code, "force": force, "password": password],
            as: UserProfile.self
        )
    }

    /// Everyone this household could still let in: open, redeemed and expired
    /// invites. Codes themselves are gone — the server keeps only hashes.
    func invites() async throws -> [InviteInfo] {
        try await send("GET", "/auth/invites", as: [InviteInfo].self)
    }

    /// Revoke an unredeemed invite; whoever holds the code can no longer join.
    func revokeInvite(id: UUID) async throws {
        try await raw("DELETE", "/auth/invites/\(id.uuidString.lowercased())")
    }

    func apiTokens() async throws -> [APIToken] {
        try await send("GET", "/auth/tokens", as: [APIToken].self)
    }

    /// Mint a personal API token for an AI client. The returned token string
    /// is shown exactly once — the server stores only its hash.
    func createAPIToken(label: String, expiresInDays: Int?) async throws -> APITokenCreated {
        try await send(
            "POST", "/auth/tokens",
            json: ["label": label, "expires_in_days": expiresInDays],
            as: APITokenCreated.self
        )
    }

    /// Whatever AI client holds this token stops working immediately.
    func revokeAPIToken(id: UUID) async throws {
        try await raw("DELETE", "/auth/tokens/\(id.uuidString.lowercased())")
    }

    func ingredient(id: UUID) async throws -> IngredientInfo {
        try await send("GET", "/ingredients/\(id.uuidString.lowercased())", as: IngredientInfo.self)
    }

    /// Exact lookup, folded the same way a write is: `named: "fresh mint"`
    /// finds the "mint" it would be filed under. nil when no ingredient would
    /// claim that name.
    func ingredient(named name: String) async throws -> IngredientInfo? {
        try await send(
            "GET", "/ingredients",
            query: [URLQueryItem(name: "name", value: name)],
            as: [IngredientInfo].self
        ).first
    }

    /// The household's ingredient catalogue. `valueTier` nil means any verdict.
    func ingredients(
        search: String? = nil,
        staplesOnly: Bool = false,
        valueTier: ValueTier? = nil,
        sort: IngredientSort = .name
    ) async throws -> [IngredientInfo] {
        var query: [URLQueryItem] = []
        if let search, !search.isEmpty { query.append(URLQueryItem(name: "search", value: search)) }
        if staplesOnly { query.append(URLQueryItem(name: "staples_only", value: "true")) }
        if let valueTier { query.append(URLQueryItem(name: "value_tier", value: valueTier.rawValue)) }
        if sort != .name { query.append(URLQueryItem(name: "sort", value: sort.rawValue)) }
        return try await send("GET", "/ingredients", query: query, as: [IngredientInfo].self)
    }

    /// Find-or-create by canonical name, carrying curation — used when filing
    /// an old spelling under the name a new write would use.
    func createIngredient(
        name: String, aisle: String?, isStaple: Bool, valueTier: ValueTier, valueNote: String?
    ) async throws -> IngredientInfo {
        try await send(
            "POST", "/ingredients",
            json: [
                "name": name,
                "aisle": aisle,
                "is_staple": isStaple,
                "value_tier": valueTier.rawValue,
                "value_note": valueNote,
            ],
            as: IngredientInfo.self
        )
    }

    /// 409 while anything still references it — the detail says what to do.
    func deleteIngredient(id: UUID) async throws {
        try await raw("DELETE", "/ingredients/\(id.uuidString.lowercased())")
    }

    func ingredientDuplicates() async throws -> DuplicatesPayload {
        try await send("GET", "/ingredients/duplicates", as: DuplicatesPayload.self)
    }

    /// Fold `duplicateIds` into the keeper: every recipe line, meal and list
    /// line pointing at a duplicate is repointed, then the duplicates are
    /// deleted. Not reversible; the keeper keeps its own curation.
    func mergeIngredients(keeperId: UUID, duplicateIds: [UUID]) async throws -> MergeResult {
        try await send(
            "POST", "/ingredients/\(keeperId.uuidString.lowercased())/merge",
            json: ["duplicate_ids": duplicateIds.map { $0.uuidString.lowercased() }],
            as: MergeResult.self
        )
    }

    func updateIngredient(
        id: UUID,
        aisle: String? = nil,
        isStaple: Bool? = nil,
        valueTier: ValueTier? = nil,
        valueNote: String? = nil
    ) async throws -> IngredientInfo {
        var payload: [String: Any?] = [:]
        if let aisle { payload["aisle"] = aisle }
        if let isStaple { payload["is_staple"] = isStaple }
        if let valueTier { payload["value_tier"] = valueTier.rawValue }
        if let valueNote { payload["value_note"] = valueNote }  // "" clears the note server-side
        return try await send(
            "PATCH", "/ingredients/\(id.uuidString.lowercased())", json: payload, as: IngredientInfo.self
        )
    }

    func recipes(
        search: String?, sort: RecipeSort = .title, tag: String? = nil, maxTotalMinutes: Int? = nil
    ) async throws -> [RecipeSummary] {
        var query: [URLQueryItem] = []
        if let search, !search.isEmpty { query.append(URLQueryItem(name: "search", value: search)) }
        if sort != .title { query.append(URLQueryItem(name: "sort", value: sort.rawValue)) }
        if let tag, !tag.isEmpty { query.append(URLQueryItem(name: "tag", value: tag)) }
        if let maxTotalMinutes { query.append(URLQueryItem(name: "max_total_minutes", value: String(maxTotalMinutes))) }
        return try await send("GET", "/recipes", query: query, as: [RecipeSummary].self)
    }

    func recipe(id: UUID) async throws -> Recipe {
        try await send("GET", "/recipes/\(id.uuidString.lowercased())", as: Recipe.self)
    }

    /// Ask the household's assistant to write this recipe's cook-mode steps
    /// (Q29). A 409 says no assistant is set up, and how to set one up.
    func askAssistantForSteps(recipeId: UUID) async throws -> Recipe {
        try await send("POST", "/recipes/\(recipeId.uuidString.lowercased())/steps/ask", as: Recipe.self)
    }

    /// Nil on a server older than cook mode, which has no such endpoint.
    func assistant() async throws -> AssistantState? {
        do {
            return try await send("GET", "/household/assistant", as: AssistantState.self)
        } catch APIError.server(status: 404, detail: _) {
            return nil
        }
    }

    /// 409 when a meal still uses the recipe — the detail names the way out.
    func deleteRecipe(id: UUID) async throws {
        try await raw("DELETE", "/recipes/\(id.uuidString.lowercased())")
    }

    func uploadRecipePhoto(id: UUID, jpeg: Data) async throws -> Recipe {
        let request = try request(
            "PUT", "/recipes/\(id.uuidString.lowercased())/photo", body: jpeg, contentType: "image/jpeg"
        )
        let data = try await perform(request)
        return try Self.decoder().decode(Recipe.self, from: data)
    }

    func removeRecipePhoto(id: UUID) async throws -> Recipe {
        try await send("DELETE", "/recipes/\(id.uuidString.lowercased())/photo", as: Recipe.self)
    }

    func ingest(url: String) async throws -> IngestResponse {
        try await send("POST", "/recipes/ingest", json: ["url": url], as: IngestResponse.self)
    }

    func meals() async throws -> [Meal] {
        try await send("GET", "/meals", as: [Meal].self)
    }

    /// The API takes recipes either as bare `recipe_ids` (all ×1) or as
    /// `recipes: [{recipe_id, scale}]`, and rejects both together. Always send
    /// the richer shape: an unscaled meal is just every scale at 1.
    private static func recipePayload(_ recipeIds: [UUID], _ scales: [UUID: Double]) -> [[String: Any]] {
        recipeIds.map { id in
            ["recipe_id": id.uuidString.lowercased(), "scale": scales[id] ?? 1]
        }
    }

    private static func linePayload(_ lines: [LooseLine]) -> [[String: Any]] {
        lines.map { line in
            var entry: [String: Any] = ["name": line.name]
            if let quantity = line.quantity { entry["quantity"] = quantity }
            if let unit = line.unit { entry["unit"] = unit }
            if let raw = line.raw { entry["raw"] = raw }
            return entry
        }
    }

    func createMeal(
        name: String,
        slots: [String],
        recipeIds: [UUID],
        scales: [UUID: Double] = [:],
        looseIngredients: [LooseLine] = []
    ) async throws -> Meal {
        try await send(
            "POST", "/meals",
            json: [
                "name": name,
                // `slot` too, for a self-hosted server older than the list.
                "slot": slots.first,
                "slots": slots,
                "recipes": Self.recipePayload(recipeIds, scales),
                "loose_ingredients": Self.linePayload(looseIngredients),
            ],
            as: Meal.self
        )
    }

    /// A true PATCH: only the arguments passed are sent, so a rename can't
    /// silently blank the meal's composition. Passing recipeIds or
    /// looseIngredients replaces that whole list (the API's contract) and
    /// re-syncs the active shopping list server-side.
    func updateMeal(
        id: UUID,
        name: String? = nil,
        slots: [String]? = nil,
        recipeIds: [UUID]? = nil,
        scales: [UUID: Double] = [:],
        looseIngredients: [LooseLine]? = nil
    ) async throws -> Meal {
        var payload: [String: Any?] = [:]
        if let name { payload["name"] = name }
        if let slots {
            payload["slot"] = Self.nullable(slots.first)
            payload["slots"] = slots
        }
        if let recipeIds { payload["recipes"] = Self.recipePayload(recipeIds, scales) }
        if let looseIngredients { payload["loose_ingredients"] = Self.linePayload(looseIngredients) }
        return try await send("PATCH", "/meals/\(id.uuidString.lowercased())", json: payload, as: Meal.self)
    }

    /// JSON `null` rather than "key absent" — see `updateRecipe`.
    private static func nullable(_ value: (some Any)?) -> Any {
        value ?? NSNull()
    }

    /// Correct a parsed recipe (#29). Only the arguments passed are sent: the
    /// endpoint is a true PATCH, and sending an untouched field would mark the
    /// recipe edited for no reason. Passing `ingredients` replaces the whole
    /// list and re-syncs the shopping list for every meal using the recipe,
    /// so only send it when a line actually changed.
    func updateRecipe(
        id: UUID,
        title: String? = nil,
        servings: Int?? = nil,
        prepMinutes: Int?? = nil,
        cookMinutes: Int?? = nil,
        imageUrl: String?? = nil,
        instructions: String?? = nil,
        tags: [String]? = nil,
        ingredients: [LooseLine]? = nil
    ) async throws -> Recipe {
        // Each of these is doubly optional: the outer nil means "not touched,
        // don't send it", the inner nil means "the user cleared it, send an
        // explicit null". `nullable` keeps the second case alive — a plain nil
        // in a `[String: Any?]` removes the key, which the server would read
        // as "leave it as it was".
        var payload: [String: Any?] = [:]
        if let title { payload["title"] = title }
        if let servings { payload["servings"] = Self.nullable(servings) }
        if let prepMinutes { payload["prep_minutes"] = Self.nullable(prepMinutes) }
        if let cookMinutes { payload["cook_minutes"] = Self.nullable(cookMinutes) }
        if let imageUrl { payload["image_url"] = Self.nullable(imageUrl) }
        if let instructions { payload["instructions"] = Self.nullable(instructions) }
        if let tags { payload["tags"] = tags }
        if let ingredients { payload["ingredients"] = Self.linePayload(ingredients) }
        return try await send("PATCH", "/recipes/\(id.uuidString.lowercased())", json: payload, as: Recipe.self)
    }

    func deleteMeal(id: UUID) async throws {
        try await raw("DELETE", "/meals/\(id.uuidString.lowercased())")
    }

    func currentPlan() async throws -> Plan {
        try await send("GET", "/plans/current", as: Plan.self)
    }

    /// Any plan by id — how an archived week's menu is read back (Q4).
    func plan(id: UUID) async throws -> Plan {
        try await send("GET", "/plans/\(id.uuidString.lowercased())", as: Plan.self)
    }

    func renamePlan(id: UUID, label: String) async throws -> Plan {
        try await send("PATCH", "/plans/\(id.uuidString.lowercased())", json: ["label": label], as: Plan.self)
    }

    func createPlan(label: String, copyFrom: UUID? = nil) async throws -> Plan {
        try await send(
            "POST", "/plans",
            json: ["label": label, "copy_from_plan_id": copyFrom?.uuidString.lowercased()],
            as: Plan.self
        )
    }

    func plans() async throws -> [PlanSummary] {
        try await send("GET", "/plans", as: [PlanSummary].self)
    }

    func archivePlan(id: UUID) async throws -> Plan {
        try await send("POST", "/plans/\(id.uuidString.lowercased())/archive", as: Plan.self)
    }

    func addMeal(planId: UUID, mealId: UUID) async throws -> Plan {
        try await send(
            "POST", "/plans/\(planId.uuidString.lowercased())/meals",
            json: ["meal_id": mealId.uuidString.lowercased()],
            as: Plan.self
        )
    }

    func removeMeal(planId: UUID, planMealId: UUID) async throws -> Plan {
        try await send(
            "DELETE", "/plans/\(planId.uuidString.lowercased())/meals/\(planMealId.uuidString.lowercased())",
            as: Plan.self
        )
    }

    func markCooked(planId: UUID, planMealId: UUID) async throws -> Plan {
        try await send(
            "POST", "/plans/\(planId.uuidString.lowercased())/meals/\(planMealId.uuidString.lowercased())/cooked",
            as: Plan.self
        )
    }

    /// Take back a mistaken "cooked" (#51): the same path, deleted. The counts
    /// come back down server-side, so the returned plan is the whole answer.
    func undoCooked(planId: UUID, planMealId: UUID) async throws -> Plan {
        try await send(
            "DELETE", "/plans/\(planId.uuidString.lowercased())/meals/\(planMealId.uuidString.lowercased())/cooked",
            as: Plan.self
        )
    }

    // MARK: Freezer

    /// What is in the freezer, oldest batch first (Q24).
    func freezer() async throws -> FreezerPayload {
        try await send("GET", "/freezer", as: FreezerPayload.self)
    }

    /// Put a batch in. Exactly one of `mealId`, `recipeId`, `label` names it —
    /// the server refuses anything else with a sentence. Every call is a new
    /// batch, never a merge. `frozenOn` is `YYYY-MM-DD`; nil means today.
    func addToFreezer(
        mealId: UUID? = nil, recipeId: UUID? = nil, label: String? = nil,
        portions: Int, note: String? = nil, frozenOn: String? = nil
    ) async throws -> FreezerItem {
        try await send(
            "POST", "/freezer",
            json: [
                "meal_id": mealId?.uuidString.lowercased(),
                "recipe_id": recipeId?.uuidString.lowercased(),
                "label": label,
                "portions": portions,
                "note": note,
                "frozen_on": frozenOn,
            ],
            as: FreezerItem.self
        )
    }

    /// A recount or a rename — a true PATCH, only what is passed is sent.
    func updateFreezerItem(id: UUID, portions: Int? = nil, label: String? = nil) async throws -> FreezerItem {
        var payload: [String: Any?] = [:]
        if let portions { payload["portions"] = portions }
        if let label { payload["label"] = label }
        return try await send("PATCH", "/freezer/\(id.uuidString.lowercased())", json: payload, as: FreezerItem.self)
    }

    /// Eat from a batch. The reply's `portions` is what is left; 0 means the
    /// batch is gone from the freezer.
    func takeFromFreezer(id: UUID, portions: Int = 1) async throws -> FreezerItem {
        try await send(
            "POST", "/freezer/\(id.uuidString.lowercased())/take", json: ["portions": portions], as: FreezerItem.self
        )
    }

    /// Print a label for a batch on the household's label printer. Only
    /// offered when `FreezerPayload.canPrintLabels` is true; a refusal (printer
    /// off, no token) is an ordinary sentence from the server.
    func printFreezerLabel(id: UUID, copies: Int = 1) async throws -> FreezerLabelResult {
        try await send(
            "POST", "/freezer/\(id.uuidString.lowercased())/label", json: ["copies": copies],
            as: FreezerLabelResult.self
        )
    }

    /// A whole batch out, whatever was left of it.
    func removeFromFreezer(id: UUID) async throws {
        try await raw("DELETE", "/freezer/\(id.uuidString.lowercased())")
    }

    // MARK: Supermarkets

    /// The household's saved stores. The active one's aisle order drives the
    /// shopping-list sort and `GET /aisles`; none active = the built-in walk.
    func supermarkets() async throws -> [Supermarket] {
        try await send("GET", "/supermarkets", as: [Supermarket].self)
    }

    /// New stores start on the built-in aisle order; 409 on a duplicate name.
    func createSupermarket(name: String) async throws -> Supermarket {
        try await send("POST", "/supermarkets", json: ["name": name], as: Supermarket.self)
    }

    /// A true PATCH: only the arguments passed are sent. `isActive: true` is
    /// "we're at this store today"; `false` goes back to the built-in order.
    /// `location` moves the store or forgets where it is; the server takes
    /// latitude and longitude together, so they always travel as a pair.
    func updateSupermarket(
        id: UUID, name: String? = nil, aisleOrder: [String]? = nil, isActive: Bool? = nil,
        location: SupermarketLocationChange? = nil
    ) async throws -> Supermarket {
        var payload: [String: Any?] = [:]
        if let name { payload["name"] = name }
        if let aisleOrder { payload["aisle_order"] = aisleOrder }
        if let isActive { payload["is_active"] = isActive }
        switch location {
        case .set(let latitude, let longitude):
            payload["latitude"] = latitude
            payload["longitude"] = longitude
        case .clear:
            payload["latitude"] = NSNull()
            payload["longitude"] = NSNull()
        case nil:
            break
        }
        return try await send(
            "PATCH", "/supermarkets/\(id.uuidString.lowercased())", json: payload, as: Supermarket.self
        )
    }

    /// If it was the active store the list falls back to the built-in order.
    func deleteSupermarket(id: UUID) async throws {
        try await raw("DELETE", "/supermarkets/\(id.uuidString.lowercased())")
    }

    /// Finished shops, newest first.
    func archivedLists() async throws -> [ArchivedListSummary] {
        try await send("GET", "/shopping-list/archived", as: [ArchivedListSummary].self)
    }
}

// MARK: - Shopping API (protocol so the offline store is testable)

struct AdhocPayload: Codable, Equatable, Sendable {
    let id: UUID
    let name: String
    let quantity: Double?
    let unit: String?
}

protocol ShoppingAPI: Sendable {
    func fetchList() async throws -> ShoppingListPayload
    func fetchAisles() async throws -> [Aisle]
    func fetchSupermarkets() async throws -> [Supermarket]
    func patchItem(id: UUID, checked: Bool?, excluded: Bool?, stapleNeeded: Bool?) async throws -> ListItem
    func addItem(_ payload: AdhocPayload) async throws -> ListItem
    func deleteItem(id: UUID) async throws
    func archiveList() async throws
    func clearBasket() async throws
}

extension APIClient: ShoppingAPI {
    func fetchList() async throws -> ShoppingListPayload {
        // Always fetch everything; staples/excluded are filtered client-side
        // so one cached payload serves every toggle offline.
        try await send(
            "GET", "/shopping-list",
            query: [
                URLQueryItem(name: "include_staples", value: "true"),
                URLQueryItem(name: "include_excluded", value: "true"),
            ],
            as: ShoppingListPayload.self
        )
    }

    func fetchAisles() async throws -> [Aisle] {
        try await send("GET", "/aisles", as: [Aisle].self)
    }

    func fetchSupermarkets() async throws -> [Supermarket] {
        try await supermarkets()
    }

    func patchItem(id: UUID, checked: Bool?, excluded: Bool?, stapleNeeded: Bool?) async throws -> ListItem {
        try await send(
            "PATCH", "/shopping-list/items/\(id.uuidString.lowercased())",
            json: ["checked": checked, "excluded": excluded, "staple_needed": stapleNeeded],
            as: ListItem.self
        )
    }

    func addItem(_ payload: AdhocPayload) async throws -> ListItem {
        try await send(
            "POST", "/shopping-list/items",
            json: [
                "id": payload.id.uuidString.lowercased(),
                "name": payload.name,
                "quantity": payload.quantity,
                "unit": payload.unit,
            ],
            as: ListItem.self
        )
    }

    /// Only ad-hoc lines can go; a 409 names the meals that still need the item.
    func deleteItem(id: UUID) async throws {
        try await raw("DELETE", "/shopping-list/items/\(id.uuidString.lowercased())")
    }

    func archiveList() async throws {
        try await raw("POST", "/shopping-list/archive")
    }

    /// Archives what was ticked; the rest moves to the new list, ids and all.
    /// Its own endpoint, so a server from before it says 404 rather than
    /// archiving everything.
    func clearBasket() async throws {
        do {
            try await raw("POST", "/shopping-list/clear-basket")
        } catch APIError.server(let status, _) where status == 404 || status == 405 {
            throw APIError.server(
                status: status,
                detail: "This server can't keep unbought items yet. Update it, or start a blank list."
            )
        }
    }
}
