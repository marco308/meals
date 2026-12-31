import Foundation
import Observation

/// The plan and meal library. Writes need a connection; **reads** fall back to
/// a disk cache (issue #33) so a cold launch in a kitchen with no signal still
/// shows the plan instead of an empty app. `isOffline` is what the views use to
/// mark the data as a saved copy — stale is useful, stale-and-unlabelled isn't.
@MainActor
@Observable
final class PlanStore {
    private(set) var plan: Plan?
    private(set) var mealLibrary: [Meal] = []
    private(set) var isLoading = false
    /// True when the last read fell back to cache.
    private(set) var isOffline = false
    var errorMessage: String?

    private let api: () -> APIClient
    private let planCache: DiskCache<Plan>
    private let mealCache: DiskCache<[Meal]>
    /// Bumped by `clearCache`. Everything here notes it before asking the
    /// server and drops a reply that comes back to a different one: that reply
    /// is about the account or household that has just been cleared away
    /// (#348). Each action also keeps the client it started with, so its
    /// second request can't go out as somebody else.
    @ObservationIgnored private var generation = 0

    init(api: @escaping () -> APIClient, directory: URL? = nil) {
        self.api = api
        let base = directory ?? DiskCache<Plan>.defaultDirectory()
        self.planCache = DiskCache(directory: base, filename: "plan-cache.json")
        self.mealCache = DiskCache(directory: base, filename: "meal-library-cache.json")
        self.plan = planCache.load()
        self.mealLibrary = mealCache.load() ?? []
    }

    private func stillCurrent(_ started: Int) throws {
        guard started == generation else { throw CancellationError() }
    }

    private func report(_ error: any Error, from started: Int) {
        // Cancelled: the screen or the account was left, so nobody to tell.
        guard started == generation, !(error is CancellationError) else { return }
        errorMessage = error.localizedDescription
    }

    func refresh() async {
        let started = generation
        isLoading = plan == nil
        defer { if started == generation { isLoading = false } }
        do {
            let current = try await api().currentPlan()
            try stillCurrent(started)
            plan = current
            isOffline = false
            planCache.save(current)
        } catch let error as APIError where error.isConnectivity {
            guard started == generation else { return }
            // Keep serving the cached plan; don't claim anything was saved —
            // only the shopping list can honestly promise a sync.
            isOffline = true
            if plan == nil { errorMessage = "\(error.localizedDescription) There's no saved copy of the plan yet." }
        } catch APIError.server(404, _) {
            guard started == generation else { return }
            plan = nil  // no active plan yet
            isOffline = false
            planCache.clear()
        } catch {
            report(error, from: started)
        }
    }

    func loadMealLibrary() async {
        let started = generation
        do {
            let meals = try await api().meals()
            try stillCurrent(started)
            mealLibrary = meals
            isOffline = false
            mealCache.save(mealLibrary)
        } catch let error as APIError where error.isConnectivity {
            guard started == generation else { return }
            isOffline = true
        } catch {
            report(error, from: started)
        }
    }

    /// Forget the account: everything on disk and in memory, and any reply
    /// still on its way. A stale plan must not outlive the session that
    /// fetched it.
    func clearCache() {
        generation += 1
        planCache.clear()
        mealCache.clear()
        plan = nil
        mealLibrary = []
        history = []
        isLoading = false
        isOffline = false
        errorMessage = nil
    }

    func createPlan(label: String, copyFrom: UUID? = nil) async {
        let started = generation
        do {
            let created = try await api().createPlan(label: label, copyFrom: copyFrom)
            try stillCurrent(started)
            plan = created
        } catch {
            report(error, from: started)
        }
    }

    private(set) var history: [PlanSummary] = []

    func loadHistory() async {
        let started = generation
        do {
            let plans = try await api().plans()
            try stillCurrent(started)
            history = plans
        } catch {
            report(error, from: started)
        }
    }

    /// Rename the current plan. The label is how a week is remembered in the
    /// history, so it's worth getting right; nothing else changes.
    func renamePlan(to label: String) async {
        guard let plan else { return }
        let started = generation
        do {
            let updated = try await api().renamePlan(id: plan.id, label: label)
            try stillCurrent(started)
            self.plan = updated
            planCache.save(updated)
        } catch {
            report(error, from: started)
        }
    }

    /// Archive the current plan (Q4). Its meals' contributions come off the
    /// active shopping list server-side.
    func archiveCurrentPlan() async {
        guard let plan else { return }
        let started = generation
        do {
            _ = try await api().archivePlan(id: plan.id)
            try stillCurrent(started)
            self.plan = nil
            await refresh()
        } catch {
            report(error, from: started)
        }
    }

    /// The label a plan gets when one is started implicitly. Same default
    /// `NewPlanSheet` offers, so both routes into a first plan agree.
    nonisolated static let implicitPlanLabel = "This week's options"

    /// Add a meal to the plan, starting a plan first if the household hasn't
    /// got one. Returns false when nothing landed, with `errorMessage` set:
    /// this used to `guard let plan else { return }`, which let the recipe
    /// screen announce "Added to plan" after doing precisely nothing.
    @discardableResult
    func addMeal(_ meal: Meal) async -> Bool {
        let started = generation
        let client = api()
        do {
            let target = try await planForWriting(client, started)
            try await put(meal, on: target, client, started)
            return true
        } catch {
            report(error, from: started)
            return false
        }
    }

    /// One recipe onto the plan as a meal of its own: the one-tap path from the
    /// recipe library. The plan is resolved *before* the meal is created, so a
    /// failure can't leave an unattached meal behind in the library.
    func addRecipe(_ recipe: Recipe) async -> Meal? {
        let started = generation
        let client = api()
        do {
            let target = try await planForWriting(client, started)
            let meal = try await client.createMeal(name: recipe.title, slots: ["dinner"], recipeIds: [recipe.id])
            try stillCurrent(started)
            mealLibrary.append(meal)
            try await put(meal, on: target, client, started)
            return meal
        } catch {
            report(error, from: started)
            return nil
        }
    }

    private func put(_ meal: Meal, on target: Plan, _ client: APIClient, _ started: Int) async throws {
        let updated = try await client.addMeal(planId: target.id, mealId: meal.id)
        try stillCurrent(started)
        plan = updated
        isOffline = false
        planCache.save(updated)
    }

    /// The plan a write should land on. `plan` can't answer this on its own:
    /// nil means both "no active plan" and "not fetched yet", and a cached copy
    /// may have been archived from another device. So the server decides, and
    /// only a real 404 starts a new plan.
    private func planForWriting(_ client: APIClient, _ started: Int) async throws -> Plan {
        do {
            let current = try await client.currentPlan()
            try stillCurrent(started)
            return current
        } catch APIError.server(404, _) {
            try stillCurrent(started)
            let created = try await client.createPlan(label: Self.implicitPlanLabel)
            try stillCurrent(started)
            plan = created
            isOffline = false
            planCache.save(created)
            return created
        }
    }

    func removeMeal(_ planMeal: PlanMeal) async {
        guard let plan else { return }
        let started = generation
        do {
            let updated = try await api().removeMeal(planId: plan.id, planMealId: planMeal.id)
            try stillCurrent(started)
            self.plan = updated
        } catch {
            report(error, from: started)
        }
    }

    func markCooked(_ planMeal: PlanMeal) async {
        guard let plan else { return }
        let started = generation
        do {
            let updated = try await api().markCooked(planId: plan.id, planMealId: planMeal.id)
            try stillCurrent(started)
            self.plan = updated
        } catch {
            report(error, from: started)
        }
    }

    func undoCooked(_ planMeal: PlanMeal) async {
        guard let plan else { return }
        let started = generation
        do {
            let updated = try await api().undoCooked(planId: plan.id, planMealId: planMeal.id)
            try stillCurrent(started)
            self.plan = updated
        } catch {
            report(error, from: started)
        }
    }

    func createMeal(
        name: String,
        slots: [String],
        recipeIds: [UUID],
        scales: [UUID: Double] = [:],
        looseIngredients: [LooseLine] = []
    ) async -> Meal? {
        let started = generation
        do {
            let meal = try await api().createMeal(
                name: name, slots: slots, recipeIds: recipeIds, scales: scales, looseIngredients: looseIngredients
            )
            try stillCurrent(started)
            mealLibrary.append(meal)
            return meal
        } catch {
            report(error, from: started)
            return nil
        }
    }

    /// Edit a meal in place (issue #16). The plan is re-fetched so the caller
    /// sees the new composition; the shopping list is re-synced server-side and
    /// the caller refreshes its store — the recalculated list is the point.
    func updateMeal(
        _ meal: Meal,
        name: String? = nil,
        slots: [String]? = nil,
        recipeIds: [UUID]? = nil,
        scales: [UUID: Double] = [:],
        looseIngredients: [LooseLine]? = nil
    ) async -> Meal? {
        let started = generation
        do {
            let updated = try await api().updateMeal(
                id: meal.id,
                name: name,
                slots: slots,
                recipeIds: recipeIds,
                scales: scales,
                looseIngredients: looseIngredients
            )
            try stillCurrent(started)
            if let index = mealLibrary.firstIndex(where: { $0.id == updated.id }) {
                mealLibrary[index] = updated
            }
            await refresh()
            return updated
        } catch {
            report(error, from: started)
            return nil
        }
    }

    /// Delete a meal outright. The API takes it off any active plan and off the
    /// shopping list first; the cooked history survives.
    func deleteMeal(_ meal: Meal) async -> Bool {
        let started = generation
        do {
            try await api().deleteMeal(id: meal.id)
            try stillCurrent(started)
            mealLibrary.removeAll { $0.id == meal.id }
            await refresh()
            return true
        } catch {
            report(error, from: started)
            return false
        }
    }
}

/// What the Recipes tab is showing: the search box, the sort and the filters
/// (mirroring the web app's).
struct RecipeQuery: Equatable, Sendable {
    var search = ""
    var sort: RecipeSort = .title
    var tag: String?
    var under30 = false

    var hasFilters: Bool { under30 || tag != nil }
    /// The whole library, whatever order it's in.
    var isUnfiltered: Bool { search.isEmpty && !hasFilters }
}

@MainActor
@Observable
final class RecipeStore {
    /// What `query` found: the Recipes tab's list.
    private(set) var recipes: [RecipeSummary] = []
    private(set) var isLoading = false
    /// True when the last read fell back to cache — so "no recipes yet" is
    /// never shown because a fetch failed (#33).
    private(set) var isOffline = false
    var errorMessage: String?
    /// Lives here so every `refresh()` respects it without threading
    /// parameters around. It is the Recipes tab's alone: anything else that
    /// picks a recipe reads `library`.
    var query = RecipeQuery()

    /// Every recipe, whatever the Recipes tab is filtered to: what the meal
    /// editor picks from (#348).
    private(set) var library: [RecipeSummary] = []
    /// True when the last `loadLibrary()` fell back to cache.
    private(set) var isLibraryOffline = false

    private let api: () -> APIClient
    private let libraryCache: DiskCache<[RecipeSummary]>
    private let detailCache: DiskCache<[UUID: Recipe]>
    /// Recipes opened at least once, kept so the method is readable in a
    /// kitchen with no signal.
    private var details: [UUID: Recipe] = [:]
    /// As in `PlanStore`: a reply that started under another generation is
    /// about an account or household that has been cleared away.
    @ObservationIgnored private var generation = 0
    /// The latest `refresh()` and `loadLibrary()`. Replies can overtake each
    /// other, and only the newest question's answer counts.
    @ObservationIgnored private var refreshTicket = 0
    @ObservationIgnored private var libraryTicket = 0

    init(api: @escaping () -> APIClient, directory: URL? = nil) {
        self.api = api
        let base = directory ?? DiskCache<Plan>.defaultDirectory()
        self.libraryCache = DiskCache(directory: base, filename: "recipe-library-cache.json")
        self.detailCache = DiskCache(directory: base, filename: "recipe-detail-cache.json")
        let saved = libraryCache.load() ?? []
        self.library = saved
        self.recipes = saved
        self.details = detailCache.load() ?? [:]
    }

    func refresh() async {
        refreshTicket += 1
        let ticket = refreshTicket
        let query = self.query
        isLoading = recipes.isEmpty
        defer { if ticket == refreshTicket { isLoading = false } }
        do {
            let found = try await api().recipes(
                search: query.search, sort: query.sort, tag: query.tag, maxTotalMinutes: query.under30 ? 30 : nil
            )
            guard ticket == refreshTicket else { return }
            recipes = found
            isOffline = false
            // A search result isn't the library, and restoring one on next
            // launch would look like data loss.
            if query.isUnfiltered { keepLibrary(found) }
        } catch let error as APIError where error.isConnectivity {
            if ticket == refreshTicket { isOffline = true }
        } catch {
            if ticket == refreshTicket { report(error) }
        }
    }

    /// Bring `library` up to date without touching the Recipes tab's list.
    func loadLibrary() async {
        libraryTicket += 1
        let ticket = libraryTicket
        do {
            let all = try await api().recipes(search: nil)
            if ticket == libraryTicket { keepLibrary(all) }
        } catch let error as APIError where error.isConnectivity {
            if ticket == libraryTicket { isLibraryOffline = true }
        } catch {
            if ticket == libraryTicket { report(error) }
        }
    }

    private func keepLibrary(_ all: [RecipeSummary]) {
        library = all
        isLibraryOffline = false
        libraryCache.save(all)
    }

    private func report(_ error: any Error) {
        // Cancelled: the screen was left, so there is nobody to tell.
        guard !(error is CancellationError) else { return }
        errorMessage = error.localizedDescription
    }

    private func stillCurrent(_ started: Int) throws {
        guard started == generation else { throw CancellationError() }
    }

    /// A recipe in full, from the server when it can be reached and from the
    /// last-seen copy when it can't — a recipe you've opened once stays
    /// readable in a kitchen with no signal (#33).
    func detail(id: UUID) async throws -> Recipe {
        let started = generation
        do {
            let recipe = try await api().recipe(id: id)
            try stillCurrent(started)
            isOffline = false
            details[id] = recipe
            detailCache.save(details)
            return recipe
        } catch let error as APIError where error.isConnectivity {
            try stillCurrent(started)
            guard let cached = details[id] else { throw error }
            isOffline = true
            return cached
        }
    }

    /// Save a correction to a parsed recipe (#29). `ingredients` is only sent
    /// when a line actually changed — that's what decides whether the server
    /// re-syncs every meal using the recipe.
    func update(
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
        let started = generation
        let updated = try await api().updateRecipe(
            id: id,
            title: title,
            servings: servings,
            prepMinutes: prepMinutes,
            cookMinutes: cookMinutes,
            imageUrl: imageUrl,
            instructions: instructions,
            tags: tags,
            ingredients: ingredients
        )
        try stillCurrent(started)
        await cacheUpdate(updated)
        return updated
    }

    func uploadPhoto(id: UUID, jpeg: Data) async throws -> Recipe {
        let started = generation
        let updated = try await api().uploadRecipePhoto(id: id, jpeg: jpeg)
        try stillCurrent(started)
        await cacheUpdate(updated)
        return updated
    }

    func removePhoto(id: UUID) async throws -> Recipe {
        let started = generation
        let updated = try await api().removeRecipePhoto(id: id)
        try stillCurrent(started)
        await cacheUpdate(updated)
        return updated
    }

    private func cacheUpdate(_ updated: Recipe) async {
        details[updated.id] = updated
        detailCache.save(details)
        await refresh()
    }

    /// Forget the account: everything on disk and in memory, the Recipes
    /// tab's search and filters, and any reply still on its way.
    func clearCache() {
        generation += 1
        refreshTicket += 1
        libraryTicket += 1
        libraryCache.clear()
        detailCache.clear()
        recipes = []
        library = []
        details = [:]
        query = RecipeQuery()
        isLoading = false
        isOffline = false
        isLibraryOffline = false
        errorMessage = nil
    }

    /// Delete a recipe from the library (issue #14). Returns nil on success or
    /// a message to show: a 409 means meals still use it, and the user needs to
    /// know *which* ones, not just that some exist. The row disappears
    /// immediately and comes back if the server refuses.
    func delete(id: UUID) async -> String? {
        let started = generation
        let ticket = refreshTicket
        let snapshot = recipes
        recipes.removeAll { $0.id == id }
        // Put the row back, unless what's on screen has been fetched since.
        func restore() {
            if ticket == refreshTicket { recipes = snapshot }
        }
        do {
            try await api().deleteRecipe(id: id)
            if started == generation { library.removeAll { $0.id == id } }
            return nil
        } catch APIError.server(409, let detail) {
            guard started == generation else { return nil }
            restore()
            return await inUseMessage(recipeId: id) ?? detail
        } catch {
            guard started == generation else { return nil }
            restore()
            // Cancelled: nobody to tell, but the recipe may well still be there.
            return error is CancellationError ? nil : error.localizedDescription
        }
    }

    /// Names the meals blocking a delete. Best-effort: if the lookup itself
    /// fails the caller falls back to the API's own wording.
    private func inUseMessage(recipeId: UUID) async -> String? {
        guard let meals = try? await api().meals() else { return nil }
        let users = meals.filter { $0.recipes.contains { $0.id == recipeId } }.map(\.name)
        guard !users.isEmpty else { return nil }
        let list = users.joined(separator: ", ")
        return users.count == 1
            ? "'\(list)' still uses this recipe. Remove it from that meal first, then delete the recipe."
            : "These meals still use this recipe: \(list). Remove it from them first, then delete the recipe."
    }

    func ingest(url: String) async throws -> IngestResponse {
        let started = generation
        let result = try await api().ingest(url: url)
        try stillCurrent(started)
        await refresh()
        return result
    }
}
