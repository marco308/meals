import Foundation

// DTOs mirroring the Meals API responses (snake_case JSON decoded with
// .convertFromSnakeCase). Timestamps stay as strings — the app never does
// date math on them, so decoding stays robust across backends.

struct UserProfile: Codable, Equatable, Sendable {
    let id: UUID
    let email: String
    let displayName: String
    /// The household this account is in (Q19: a server holds many). Optional
    /// because a build can outlive the server it talks to, and a server from
    /// before Q19 sends neither — a missing name must not be a decode error.
    let householdId: UUID?
    let householdName: String?
    /// Which member leads the household (Q23): the account it is billed to, and
    /// the only one who may invite or remove people. Optional for the same
    /// reason as the two above — a server from before Q23 doesn't send it, and
    /// a build must not decode-fail against one.
    let householdLeadUserId: UUID?
    /// False for an account made through the server's identity provider (Q33)
    /// that has never set a password. Such an account confirms what a password
    /// would (deleting it, setting a first password, leaving a household that
    /// would go with it) by signing in there again instead. nil from a server
    /// older than that, where every account has a password.
    var hasPassword: Bool? = nil

    /// Whether this account confirms things with a password (true when the
    /// server didn't say: those servers have no other way).
    var confirmsWithPassword: Bool { hasPassword ?? true }

    /// Whether to offer this account the things only a lead can do.
    ///
    /// **True when the server didn't say**, which looks like the wrong way
    /// round and isn't. A Q23 server always names a lead, so a missing field
    /// means the server predates the lead entirely — and on that server every
    /// member really can invite, exactly as Q19 had it. Hiding the button there
    /// would break a working feature against a server that was going to allow
    /// it. The server is the one enforcing this either way; this only decides
    /// whether to offer the control or let it be refused.
    var leadsHousehold: Bool { householdLeadUserId == nil || householdLeadUserId == id }
}

/// A household and everyone in it (`GET /auth/household`). Every member can
/// read this; only the lead can change who is in it (Q23).
struct Household: Codable, Equatable, Sendable {
    let id: UUID
    let name: String
    let leadUserId: UUID?
    let members: [HouseholdMember]
}

struct HouseholdMember: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let displayName: String
    let email: String
    let createdAt: String
    let isLead: Bool
    /// Who admitted them, from the invite they redeemed. Nil for whoever
    /// started the household, and nil once their inviter deletes their account.
    let invitedByUserId: UUID?
}

/// Result of `DELETE /auth/household/members/{id}`. `youLeft` is the difference
/// between "they are gone" and "you are" — when it's true the app is looking at
/// a household it is no longer in and has to reload everything.
struct MemberRemoved: Codable, Sendable {
    let removedUserId: UUID
    let youLeft: Bool
    let detail: String
}

/// A single-use code that lets one more person register into this household
/// (`POST /auth/invites`). `code` comes back exactly once and is never
/// recoverable — the server stores only its hash.
struct InviteCreated: Codable, Sendable {
    let id: UUID
    let code: String
    /// A string, like every other timestamp here — the decoder has no date
    /// strategy on purpose, so a server that changes its date format can't
    /// turn a working screen into a decode failure.
    let expiresAt: String

    /// "2 August 2026", or nil if the timestamp isn't one we recognise — in
    /// which case the sheet says the code is single-use and leaves it there.
    var expiryLabel: String? {
        guard expiresAt.count >= 10 else { return nil }
        let parts = expiresAt.prefix(10).split(separator: "-")
        guard parts.count == 3, let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2]),
              (1...12).contains(month)
        else { return nil }
        let names = [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ]
        return "\(day) \(names[month - 1]) \(year)"
    }
}

/// An invite on the books (`GET /auth/invites`): status only — the code
/// itself is hashed server-side the moment it's minted, so a list can never
/// leak one.
struct InviteInfo: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let createdAt: String
    let expiresAt: String
    let acceptedAt: String?

    enum Status: Equatable {
        case open
        case redeemed
        case expired
    }

    /// `now` is injectable for tests; ISO-8601 timestamps compare correctly
    /// as strings, so this stays inside the no-date-math convention.
    func status(now: String = TimestampLabel.nowUTC()) -> Status {
        if acceptedAt != nil { return .redeemed }
        return String(expiresAt.prefix(19)) <= String(now.prefix(19)) ? .expired : .open
    }
}

/// A personal API token's metadata (`GET /auth/tokens`). Only creation ever
/// returns the token string itself, and only once.
struct APIToken: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let label: String?
    let createdAt: String
    let expiresAt: String?
    let lastUsedAt: String?
}

/// `POST /auth/tokens` — carries the plaintext token, shown exactly once.
struct APITokenCreated: Codable, Sendable {
    let id: UUID
    let label: String?
    let token: String
}

/// "2 Aug 2026" from an ISO timestamp — for lists of records (invites,
/// tokens, previous shops). Reads the string prefix like `CookedHistory`
/// does; no Date round-trip, so a backend's date format can't break a screen.
enum TimestampLabel {
    static func day(_ timestamp: String?) -> String? {
        guard let timestamp, timestamp.count >= 10 else { return nil }
        let parts = timestamp.prefix(10).split(separator: "-")
        guard parts.count == 3, let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2]),
              (1...12).contains(month)
        else { return nil }
        let names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        return "\(day) \(names[month - 1]) \(year)"
    }

    /// The current moment in the same shape the server's timestamps take, for
    /// string comparison (expiry checks). Generated locally, never parsed.
    static func nowUTC() -> String {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        formatter.timeZone = TimeZone(identifier: "UTC")
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter.string(from: Date())
    }
}

struct AuthResponse: Codable, Sendable {
    let token: String
    let user: UserProfile
}

/// Result of DELETE /auth/me. `householdDeleted` is true when the account was
/// the last member and the household's shared data went with it.
struct AccountDeleted: Codable, Sendable {
    let householdDeleted: Bool
    let detail: String
}

/// What the server expects of native clients (GET /client-config). Builds below
/// `minIosBuild` are refused with 426 on everything except the offline-queue
/// endpoints; builds below `currentIosBuild` just get a nudge.
struct ClientConfig: Codable, Equatable, Sendable {
    let apiVersion: String
    let minIosBuild: Int
    let currentIosBuild: Int
    let upgradeUrl: String?
    /// Whether this server can send email at all. Optional is load-bearing: a
    /// server older than this build doesn't send the key, and absent has to
    /// mean "assume it works" rather than a decode failure that would take the
    /// whole config — including the upgrade floor — down with it.
    let passwordResetEnabled: Bool?
    var recipePhotoUploads: Bool? = nil
    var recipePhotoMaxBytes: Int? = nil
    /// Whether the server signs people in through an identity provider (Q33,
    /// #286), and what to call it on the button ("Continue with …"). Absent on
    /// older servers, which offer nothing of the kind.
    var oidcEnabled: Bool? = nil
    var oidcProviderName: String? = nil
}

/// Where to send the person to sign in at the identity provider
/// (`POST /auth/oidc/start` and `/auth/oidc/reauth`).
struct OidcRedirect: Codable, Sendable {
    let authorizationUrl: String
}

/// What a trip to the identity provider earned (`POST /auth/oidc/complete`).
/// A token for a sign-in or a re-authentication; none for a link.
struct OidcCompletion: Codable, Sendable {
    let intent: String
    let token: String?
    let user: UserProfile
    /// Anything worth saying beside the success, as a sentence.
    let detail: String?
}

struct RecipeSummary: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let title: String
    let sourceUrl: String?
    let servings: Int?
    let prepMinutes: Int?
    let cookMinutes: Int?
    let tags: [String]
    /// Optional here as well as on `Recipe`: a backend that predates thumbnails
    /// on the listing simply doesn't send it.
    var imageUrl: String? = nil
    // Optional so the app still decodes against a backend that predates the
    // cooked-history fields.
    var timesCooked: Int? = nil
    var lastCookedAt: String? = nil
    /// Only present when the recipe is read as part of a meal: the batch-cooking
    /// multiple for *that* meal (#32). nil means ×1, which is what a backend
    /// without scaling means too.
    var scale: Double? = nil
    /// How many that scaled share feeds (#53) — `servings` above stays the
    /// recipe's own figure, so this is a separate key rather than a redefined
    /// one. nil on a backend without it, or a recipe that doesn't say.
    var scaledServings: Int? = nil

    var totalMinutes: Int? {
        let total = (prepMinutes ?? 0) + (cookMinutes ?? 0)
        return total > 0 ? total : nil
    }

    var cookedSummary: String? { CookedHistory.summary(times: timesCooked, lastCookedAt: lastCookedAt) }
}

/// "cooked 12×" / "last cooked in May" — the phrasing for a recipe's or meal's
/// usage count (issue #13). Never says "never cooked": a library full of
/// zeroes shouldn't nag.
enum CookedHistory {
    static func summary(times: Int?, lastCookedAt: String?) -> String? {
        guard let times, times > 0 else { return nil }
        let count = "cooked \(times)×"
        guard let month = monthLabel(lastCookedAt) else { return count }
        return "\(count) · last \(month)"
    }

    /// Timestamps stay strings app-wide (see the note above), so this reads the
    /// ISO-8601 prefix rather than round-tripping through a formatter.
    static func monthLabel(_ timestamp: String?) -> String? {
        guard let timestamp, timestamp.count >= 7 else { return nil }
        let parts = timestamp.prefix(7).split(separator: "-")
        guard parts.count == 2, let year = Int(parts[0]), let month = Int(parts[1]), (1...12).contains(month) else {
            return nil
        }
        let names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        return "\(names[month - 1]) \(year)"
    }
}

/// Is the posh version of an ingredient worth the money? Recorded once per
/// ingredient and surfaced where the decision is actually made — standing in
/// front of the shelf.
enum ValueTier: String, CaseIterable, Identifiable, Sendable {
    case premium
    case budget
    case any

    var id: String { rawValue }

    /// Tolerant of missing/unknown values so older caches and backends render.
    init(raw: String?) {
        self = ValueTier(rawValue: raw ?? "") ?? .any
    }

    var label: String {
        switch self {
        case .premium: "Worth paying up for"
        case .budget: "Own-brand is fine"
        case .any: "No strong opinion"
        }
    }

    var short: String {
        switch self {
        case .premium: "Premium"
        case .budget: "Budget"
        case .any: "No opinion"
        }
    }

    var badge: String {
        switch self {
        case .premium: "⭐"
        case .budget: "💷"
        case .any: ""
        }
    }
}

/// One ingredient line of a recipe or meal. Not `Identifiable`: the API sends no
/// id for the line itself, and `ingredientId` is the food's, which two lines can
/// share (butter for the pastry, butter for the filling). Lists of them go
/// through `rows` (#349).
struct RecipeLine: Codable, Equatable, Sendable {
    let ingredientId: UUID
    let name: String
    let aisle: String
    let isStaple: Bool
    let quantity: Double?
    let unit: String?
    let display: String
    let raw: String?
    // Optional so responses from an older backend still decode.
    var valueTier: String? = nil
    var valueNote: String? = nil
    /// "tsp"/"tbsp" when an ml amount was written in spoons (Q28).
    var displayUnit: String? = nil

    var tier: ValueTier { ValueTier(raw: valueTier) }

    /// The line as an editor holds it: back in the spoons it was written in,
    /// so saving it unchanged keeps "1 tsp" rather than turning it into 5 ml.
    var editable: LooseLine {
        if unit == "ml", let quantity, let spoon = displayUnit, let size = MealsUnits.spoonML[spoon] {
            return LooseLine(name: name, quantity: quantity / size, unit: spoon)
        }
        return LooseLine(name: name, quantity: quantity, unit: unit)
    }

    /// The line exactly as it stands, scraped text included, for a write that
    /// changes something else (the order) and must leave the line alone.
    var unchanged: LooseLine {
        var line = editable
        line.raw = raw
        return line
    }
}

/// A recipe line with an identity a list can use: the food, and which of its
/// lines this is. It follows a line that is dragged to a new place, which its
/// position alone would not.
struct RecipeLineRow: Identifiable, Equatable, Sendable {
    struct ID: Hashable, Sendable {
        let ingredientId: UUID
        let occurrence: Int
    }

    let id: ID
    /// Where the line is in the whole list.
    let index: Int
    let line: RecipeLine
}

extension [RecipeLine] {
    var rows: [RecipeLineRow] {
        var seen: [UUID: Int] = [:]
        return enumerated().map { index, line in
            let occurrence = seen[line.ingredientId, default: 0]
            seen[line.ingredientId] = occurrence + 1
            return RecipeLineRow(id: .init(ingredientId: line.ingredientId, occurrence: occurrence), index: index, line: line)
        }
    }
}

struct Recipe: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let title: String
    let sourceUrl: String?
    let servings: Int?
    let prepMinutes: Int?
    let cookMinutes: Int?
    let imageUrl: String?
    let instructions: String?
    let tags: [String]
    let parseSource: String
    let edited: Bool
    /// `var` so the order can change on screen before the server confirms it.
    var ingredients: [RecipeLine]
    var imageUploaded: Bool? = nil
    var timesCooked: Int? = nil
    var lastCookedAt: String? = nil
    // Cook mode (Q29). Optional so an older server and an older cache still
    // decode; a recipe without them simply has no Cook button.
    var steps: [RecipeStep]? = nil
    /// "matched" (found by name on the server) or "ai" (the household's
    /// assistant wrote them). A plain string: a server vocabulary.
    var stepsSource: String? = nil
    var stepsOutdated: Bool? = nil
    var stepsRequestedAt: String? = nil

    var cookedSummary: String? { CookedHistory.summary(times: timesCooked, lastCookedAt: lastCookedAt) }
    var cookSteps: [RecipeStep] { steps ?? [] }
    var stepsWrittenByAssistant: Bool { stepsSource == "ai" }

    /// Cook mode's "Everything else": every line whose food `step` doesn't
    /// use. A step names foods, not lines, so a food on two lines is on both
    /// or neither.
    func rows(besides step: RecipeStep) -> [RecipeLineRow] {
        let here = Set(step.ingredients.map(\.ingredientId))
        return ingredients.rows.filter { !here.contains($0.line.ingredientId) }
    }
}

/// One step of a recipe's method, with the ingredients it uses (Q29).
struct RecipeStep: Codable, Identifiable, Equatable, Sendable {
    let number: Int
    let section: String?
    let text: String
    /// The step as it should be read aloud: "200 grams", "half a teaspoon".
    let spoken: String
    let ingredients: [StepIngredient]

    var id: Int { number }
}

/// Not `Identifiable`: an assistant may list a food twice in one step, with an
/// amount for each.
struct StepIngredient: Codable, Equatable, Sendable {
    let ingredientId: UUID
    let name: String
    /// How much this step uses; nil when it uses it again without more.
    let amount: String?
}

/// The household's own assistant, as GET /household/assistant describes it.
struct AssistantState: Codable, Equatable, Sendable {
    let configured: Bool
    let host: String?
    let autoPrepare: Bool
}

struct IngestResponse: Codable, Sendable {
    let recipe: Recipe
    let cached: Bool
}

struct Meal: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let name: String
    /// The first of `slots`, and all a server older than the list sends.
    let slot: String?
    let recipes: [RecipeSummary]
    let looseIngredients: [RecipeLine]
    var timesCooked: Int? = nil
    var lastCookedAt: String? = nil
    /// Every slot the meal can fill ("breakfast or lunch"). Optional so older
    /// servers and older caches still decode; read it through `allSlots`.
    var slots: [String]? = nil

    var allSlots: [String] { slots ?? slot.map { [$0] } ?? [] }

    /// "Breakfast or lunch", or nil for a meal with no slot.
    var slotsLabel: String? {
        allSlots.isEmpty ? nil : allSlots.joined(separator: " or ").capitalizedFirst
    }

    var cookedSummary: String? { CookedHistory.summary(times: timesCooked, lastCookedAt: lastCookedAt) }
}

struct PlanMeal: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let meal: Meal
    let cookedAt: String?
}

struct Plan: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let label: String
    let status: String
    let meals: [PlanMeal]
    // Optional so caches written by older app versions still decode.
    var archivedAt: String? = nil

    /// The plan in sections, one per combination of slots, in meal-of-the-day
    /// order: "Breakfast", "Breakfast or lunch", "Lunch", "Dinner", "Snack",
    /// "Other", then anything a household made up, alphabetically. A meal
    /// with no slot goes under "Other". Meals keep the server's order within
    /// a section, which is what puts the cooked ones last.
    var slots: [(slot: String, meals: [PlanMeal])] {
        var order: [[String]] = []
        var grouped: [[String]: [PlanMeal]] = [:]
        for planMeal in meals {
            let slots = planMeal.meal.allSlots
            let key = slots.isEmpty ? ["other"] : slots
            if grouped[key] == nil { order.append(key) }
            grouped[key, default: []].append(planMeal)
        }
        return order.sorted(by: MealSlots.precedes)
            .map { (slot: $0.joined(separator: " or "), meals: grouped[$0] ?? []) }
    }
}

/// The slots every meal editor offers, in the order they happen in a day.
/// The same list and order the API stores them in (`services/slots.py`) and
/// the web app shows them in (`web/js/views/meals.js`).
enum MealSlots {
    static let suggested = ["breakfast", "lunch", "dinner", "snack", "other"]

    /// Suggested slots by their place in the day, anything else after them
    /// alphabetically; a list of slots compares one slot at a time, so
    /// "breakfast" comes before "breakfast or lunch", which comes before "lunch".
    static func precedes(_ lhs: [String], _ rhs: [String]) -> Bool {
        for (a, b) in zip(lhs, rhs) where a != b {
            return precedes(a, b)
        }
        return lhs.count < rhs.count
    }

    static func precedes(_ lhs: String, _ rhs: String) -> Bool {
        switch (suggested.firstIndex(of: lhs), suggested.firstIndex(of: rhs)) {
        case let (a?, b?): a < b
        case (_?, nil): true
        case (nil, _?): false
        case (nil, nil): lhs < rhs
        }
    }
}

struct PlanSummary: Codable, Identifiable, Equatable, Hashable, Sendable {
    let id: UUID
    let label: String
    let startsOn: String?
    let status: String
    let mealCount: Int
}

struct ItemSource: Codable, Equatable, Sendable {
    let adHoc: Bool
    let mealName: String?
    let recipeTitle: String?
    let quantity: Double?
    // Optional so caches written by older app versions still decode.
    var mealId: UUID? = nil
    var recipeId: UUID? = nil
}

struct ListItem: Codable, Identifiable, Equatable, Sendable {
    var id: UUID
    var ingredientId: UUID
    var name: String
    var aisle: String
    var aisleLabel: String
    var isStaple: Bool
    var quantity: Double?
    var unit: String?
    var display: String
    var checked: Bool
    var excluded: Bool
    // Staple marked "I'm low" in the staples check — shown on the main list.
    // Optional so caches written by older app versions still decode.
    var stapleNeeded: Bool? = nil
    var valueTier: String? = nil
    var valueNote: String? = nil
    var sources: [ItemSource]

    var neededBy: [String] {
        Array(Set(sources.compactMap(\.mealName))).sorted()
    }

    var isNeededStaple: Bool { stapleNeeded ?? false }
    var tier: ValueTier { ValueTier(raw: valueTier) }

    /// Deletable: nothing but hand-adds put it here (matches the server's own
    /// `is_adhoc_only` — a meal-sourced line would 409).
    var isAdhocOnly: Bool { sources.allSatisfy(\.adHoc) }
}

/// One staple in the staples check, however many lines it has on the list
/// (Q28): salt in grams and salt "to taste" are still one thing to look for
/// in the cupboard. Marking it low marks every line of it.
struct StapleCheckEntry: Identifiable, Equatable, Sendable {
    let items: [ListItem]

    var id: UUID { items[0].ingredientId }
    var name: String { items[0].name }
    var aisle: String { items[0].aisle }
    var isNeededStaple: Bool { items.contains(where: \.isNeededStaple) }
    var neededBy: [String] { Array(Set(items.flatMap(\.neededBy))).sorted() }
}

struct ShoppingListPayload: Codable, Equatable, Sendable {
    let id: UUID
    let status: String
    var items: [ListItem]
    let hiddenStaples: Int
}

struct Aisle: Codable, Equatable, Hashable, Sendable {
    let emoji: String
    let label: String
}

/// A saved store and its aisle walking order (`GET /supermarkets`). The
/// active one's order is what the shopping list sorts by and what `/aisles`
/// returns — the rest of the app follows along without knowing supermarkets
/// exist.
///
/// A store can also say where it is (Q25), so a phone standing in it can sort
/// by its walk for itself. All three are nil on a store with no location and
/// on a server from before they existed; `radiusM` is the server's effective
/// radius, its default filled in.
struct Supermarket: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let name: String
    let aisleOrder: [String]
    let isActive: Bool
    var latitude: Double? = nil
    var longitude: Double? = nil
    var radiusM: Int? = nil

    var isLocated: Bool { latitude != nil && longitude != nil }
}

/// A change to where a store is, for `updateSupermarket`: set it (from place
/// search, the shop's own coordinates) or forget it.
enum SupermarketLocationChange: Equatable, Sendable {
    case set(latitude: Double, longitude: Double)
    case clear
}

/// One batch in the freezer (`GET /freezer`, decision Q24): what it is, how
/// many portions are left, and when it went in. `mealId` / `recipeId` say
/// where it came from while that meal or recipe still exists; both nil is free
/// text — food that never went through the plan.
struct FreezerItem: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let label: String
    let mealId: UUID?
    let recipeId: UUID?
    let portions: Int
    let note: String?
    /// A bare date, `YYYY-MM-DD`.
    let frozenOn: String

    var portionsText: String { "\(portions) portion\(portions == 1 ? "" : "s")" }

    var frozenOnDate: Date? {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .iso8601)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = .current
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.date(from: frozenOn)
    }

    /// "frozen 3 weeks ago" — the age is the point of the row.
    var frozenText: String {
        guard let date = frozenOnDate else { return "frozen \(frozenOn)" }
        if Calendar.current.isDateInToday(date) { return "frozen today" }
        let formatter = RelativeDateTimeFormatter()
        formatter.unitsStyle = .full
        return "frozen \(formatter.localizedString(for: date, relativeTo: .now))"
    }
}

/// The whole freezer, oldest batch first — that is the one to eat next.
struct FreezerPayload: Codable, Equatable, Sendable {
    let items: [FreezerItem]
    let totalPortions: Int
    /// The server has a label printer and this household a token for it.
    /// Optional because servers before freezer labels don't send it.
    let canPrintLabels: Bool?
}

/// The reply to `POST /freezer/{id}/label`: what went on the label, which may
/// be a shortened name.
struct FreezerLabelResult: Codable, Equatable, Sendable {
    let printed: Int
    let dish: String
    let qr: Bool
}

/// A finished shop (`GET /shopping-list/archived`) — what a list looked like
/// when it was archived, for the record.
struct ArchivedListSummary: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let createdAt: String
    let archivedAt: String?
    let itemCount: Int
}

/// Ingredient-level metadata (canonical name, aisle, staple flag, premium-vs-
/// budget advice) — shared by every recipe line and list item that references
/// the ingredient.
struct IngredientInfo: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let name: String
    var aisle: String
    var aisleLabel: String
    var isStaple: Bool
    // Optional so responses from an older backend still decode.
    var valueTier: String? = nil
    var valueNote: String? = nil

    var tier: ValueTier { ValueTier(raw: valueTier) }
}

/// Ingredients that are the same food under two spellings
/// (`GET /ingredients/duplicates`). The keeper is the suggested survivor;
/// groups are name-folding facts, not guesses — "beef mince" vs "minced
/// beef" never appears here and needs a manual merge.
struct DuplicateGroup: Codable, Equatable, Sendable {
    let canonicalName: String
    let keeper: IngredientInfo
    let duplicates: [IngredientInfo]
}

/// An ingredient stored under a name a new write wouldn't use, with no twin
/// to merge into — tidied by creating the canonical row and folding this one
/// into it.
struct UnfoldedIngredient: Codable, Equatable, Sendable {
    let ingredient: IngredientInfo
    let canonicalName: String
}

struct DuplicatesPayload: Codable, Equatable, Sendable {
    let groups: [DuplicateGroup]
    let unfolded: [UnfoldedIngredient]
}

/// `POST /ingredients/{id}/merge` — the survivor and how many rows it absorbed.
struct MergeResult: Codable, Equatable, Sendable {
    let ingredient: IngredientInfo
    let merged: Int
}

/// A loose ingredient being written (meal sides, decision F1/F2): name plus
/// an optional quantity in the API's convention units.
struct LooseLine: Identifiable, Equatable, Sendable {
    let id = UUID()
    var name: String
    var quantity: Double?
    var unit: String?
    /// The text a line was scraped from. Only a write that leaves the line
    /// as it was sends it back; an edited line has outgrown it.
    var raw: String? = nil

    var display: String {
        let amount = ShoppingListStore.displayQuantity(quantity, unit)
        return amount.isEmpty ? name : "\(name) — \(amount)"
    }
}

// Fallback store-walking order used until /aisles has been fetched once.
enum AisleOrder {
    static let fallback = ["🥬", "🍞", "🥩", "❄️", "🥛", "🥫", "🍝", "🌶️", "🥤", "🍫", "🧊", "🧼", "🧴", "❓"]
}

extension String {
    /// "Lunch or dinner": only the first letter, where `capitalized` would
    /// make it "Lunch Or Dinner".
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }

    var nonEmpty: String? { isEmpty ? nil : self }
}
