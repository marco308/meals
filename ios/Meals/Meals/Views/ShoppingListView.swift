import SwiftUI

/// The aisle-sorted shopping list. Check-offs and quick adds work with no
/// signal: every interaction is applied locally and queued, then synced.
struct ShoppingListView: View {
    @Environment(ShoppingListStore.self) private var store
    @Environment(Session.self) private var session
    @State private var quickAddText = ""
    /// Why the server would refuse what's typed. Shown under the field, which
    /// keeps the text so it can be corrected rather than typed again.
    @State private var quickAddProblem: String?
    @State private var showStaplesCheck = false
    @State private var showNewListChoice = false
    @State private var newListError: String?
    @State private var showChecked = false
    /// The household's saved stores, for the "we're at Aldi today" switch.
    /// Loaded best-effort — offline, the menu simply doesn't offer the switch
    /// (the PATCH couldn't land anyway).
    @State private var markets: [Supermarket] = []
    @State private var marketError: String?
    @State private var showPreviousShops = false
    @State private var locator = StoreLocator()
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        @Bindable var store = store
        NavigationStack {
            List {
                if store.isOffline {
                    Section {
                        Label("Offline — changes will sync when you're back", systemImage: "wifi.slash")
                            .font(.callout)
                            .foregroundStyle(.orange)
                    }
                } else if store.isServerUnavailable {
                    Section {
                        Label(
                            "The server isn't answering. Changes are saved on this phone and will sync when it's back.",
                            systemImage: "exclamationmark.icloud"
                        )
                        .font(.callout)
                        .foregroundStyle(.orange)
                    }
                }

                // Standing in a saved store that isn't the household's pick:
                // sorted for it on this phone only, and said so, with a way back.
                if let here = store.storeHere {
                    Section {
                        HStack(alignment: .firstTextBaseline) {
                            Label("At \(here.name), sorted by its aisles", systemImage: "location.fill")
                                .font(.callout)
                            Spacer()
                            Button("Undo") {
                                withAnimation { store.declineStoreHere() }
                            }
                            .buttonStyle(.borderless)
                            .accessibilityLabel("Sort by the household's usual order instead")
                        }
                    }
                }

                // What the server turned down while syncing, in its own words.
                // Dropped from the queue, so this is the only place it's said.
                if let message = store.errorMessage {
                    Section {
                        HStack(alignment: .firstTextBaseline) {
                            Label(message, systemImage: "exclamationmark.triangle")
                                .font(.callout)
                                .foregroundStyle(.red)
                            Spacer()
                            Button {
                                store.errorMessage = nil
                            } label: {
                                Image(systemName: "xmark")
                            }
                            .buttonStyle(.borderless)
                            .accessibilityLabel("Dismiss")
                        }
                    }
                }

                Section {
                    HStack {
                        TextField("Add something (e.g. milk)", text: $quickAddText)
                            .onSubmit(quickAdd)
                            .onChange(of: quickAddText) { quickAddProblem = nil }
                        Button(action: quickAdd) {
                            Image(systemName: "plus.circle.fill")
                        }
                        .disabled(quickAddText.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                } footer: {
                    if let quickAddProblem {
                        Text(quickAddProblem).foregroundStyle(.red)
                    }
                }

                ForEach(store.sections, id: \.aisle) { section in
                    Section("\(section.aisle) \(section.label)") {
                        ForEach(section.items) { item in
                            ShoppingItemRow(item: item)
                        }
                    }
                }

                if store.displayItems.isEmpty {
                    ContentUnavailableView(
                        store.checkedItems.isEmpty ? "Nothing to buy" : "All checked off",
                        systemImage: store.checkedItems.isEmpty ? "cart" : "checkmark.circle",
                        description: Text(emptyHint)
                    )
                }

                // Checked-off items leave their aisle rather than the list —
                // collapsed out of the way, one tap to see or undo them.
                if !store.checkedItems.isEmpty {
                    Section {
                        DisclosureGroup(isExpanded: $showChecked) {
                            ForEach(store.checkedItems) { item in
                                ShoppingItemRow(item: item, showsAisle: true)
                            }
                        } label: {
                            Label("In the basket (\(store.checkedItems.count))", systemImage: "checkmark.circle.fill")
                                .font(.callout)
                                .foregroundStyle(.secondary)
                        }
                    }
                }

                if !store.stapleCheckItems.isEmpty && !store.includeStaples {
                    Section {
                        Button {
                            showStaplesCheck = true
                        } label: {
                            Label("Check staples (\(store.stapleCheckEntries.count))", systemImage: "cabinet")
                                .font(.callout)
                        }
                    }
                }
            }
            .navigationTitle("Shopping")
            .toolbar {
                // In the nav bar rather than the list, so it never pushes the
                // rows down under the thumb that's about to tick the next one.
                // It names the line it will put back: a fat finger rarely
                // knows which row it hit.
                ToolbarItem(placement: .topBarLeading) {
                    let last = store.lastTicked
                    Button {
                        withAnimation { store.undoLastTick() }
                    } label: {
                        // A plain HStack: the bar would drop a Label's title.
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.uturn.backward")
                            if let last {
                                Text(last.name)
                                    .lineLimit(1)
                                    .frame(maxWidth: 140)
                            }
                        }
                    }
                    .disabled(last == nil)
                    .accessibilityLabel(last.map { "Undo ticking off \($0.name)" } ?? "Nothing to undo")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Toggle("Show staples", isOn: $store.includeStaples)
                        Toggle("Show 'already have' (\(store.excludedCount))", isOn: $store.includeExcluded)
                        if !markets.isEmpty {
                            // "I'm in a different store today" — re-sort the
                            // walk without a settings trip.
                            Picker("Sorting aisles for", selection: marketSelection) {
                                Text("Default order").tag(UUID?.none)
                                ForEach(markets) { market in
                                    Text(market.name).tag(Optional(market.id))
                                }
                            }
                            .pickerStyle(.menu)
                        }
                        Button("Previous shops", systemImage: "clock.arrow.circlepath") {
                            showPreviousShops = true
                        }
                        Button("New list", systemImage: "cart.badge.plus") {
                            showNewListChoice = true
                        }
                    } label: {
                        Image(systemName: "ellipsis.circle")
                    }
                    // On the menu, not the list: it points at what it is attached to.
                    .confirmationDialog(
                        "Start a new list?",
                        isPresented: $showNewListChoice,
                        titleVisibility: .visible
                    ) {
                        if canKeepUnbought {
                            Button("Keep \(unboughtCount)") { startNewList(keepingUnbought: true) }
                        }
                        Button("Start blank", role: .destructive) { startNewList(keepingUnbought: false) }
                    } message: {
                        Text(newListMessage)
                    }
                }
            }
            .task {
                await store.sync()
                await locate()
                await loadMarkets()
            }
            .onChange(of: scenePhase) { _, phase in
                // Back from the car park with the phone in a pocket: check again.
                if phase == .active {
                    Task { await locate() }
                }
            }
            .refreshable {
                await store.sync()
                await loadMarkets()
            }
            .sheet(isPresented: $showStaplesCheck) {
                StaplesCheckView()
            }
            .sheet(isPresented: $showPreviousShops) {
                PreviousShopsView()
            }
            .alert(
                "Couldn't switch store",
                isPresented: .init(get: { marketError != nil }, set: { if !$0 { marketError = nil } })
            ) {
                Button("OK") { marketError = nil }
            } message: {
                Text(marketError ?? "")
            }
            .alert("Couldn't start a new list", isPresented: .init(get: { newListError != nil }, set: { if !$0 { newListError = nil } })) {
                Button("OK") { newListError = nil }
            } message: {
                Text(newListError ?? "")
            }
        }
    }

    /// Keeping what's left is only a different answer from starting blank when
    /// some of the list was bought and some wasn't.
    private var canKeepUnbought: Bool {
        !store.unboughtItems.isEmpty && !store.checkedItems.isEmpty
    }

    private var unboughtCount: String {
        let count = store.unboughtItems.count
        return count == 1 ? "1 unbought item" : "\(count) unbought items"
    }

    private var newListMessage: String {
        if canKeepUnbought {
            return "What's in the basket moves to Previous shops. Keep what you didn't get, or start with nothing on the list."
        }
        if store.unboughtItems.isEmpty {
            return "This one moves to Previous shops and a blank list starts."
        }
        return "Nothing is in the basket, so \(unboughtCount) will move to Previous shops with this list."
    }

    private func startNewList(keepingUnbought: Bool) {
        Task {
            do {
                try await store.startNewList(keepingUnbought: keepingUnbought)
            } catch {
                newListError = error.localizedDescription
            }
        }
    }

    private var emptyHint: String {
        if store.cache == nil {
            return "Pull to refresh once you're online — after that the list works offline."
        }
        if !store.checkedItems.isEmpty {
            return "Everything's in the basket. Start a new list from the menu, or open the basket below to undo one."
        }
        return "Add meals to the plan or quick-add items above."
    }

    /// Queued only if the server would take it. "milk 4 pints" used to be
    /// queued, refused on replay and dropped without a word.
    private func quickAdd() {
        let text = quickAddText.trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty else { return }
        let (name, quantity, unit) = Self.parseQuickAdd(text)
        if let problem = store.addAdhoc(name: name, quantity: quantity, unit: unit) {
            quickAddProblem = problem
            return
        }
        quickAddText = ""
    }

    /// The active store, as a menu-picker selection; nil = the default order.
    private var marketSelection: Binding<UUID?> {
        Binding(
            get: { markets.first(where: \.isActive)?.id },
            set: { picked in
                let active = markets.first(where: \.isActive)?.id
                guard picked != active else { return }
                Task { await switchMarket(from: active, to: picked) }
            }
        )
    }

    /// Which saved store the phone is in, if any. Only asked when the
    /// household has a store with a location, so nobody sees a location
    /// prompt for a feature they aren't using; the position stays on the phone.
    private func locate() async {
        guard !store.locatedStores.isEmpty else { return }
        if let location = await locator.currentLocation(mayAsk: true) {
            withAnimation { store.noteLocation(location) }
        }
    }

    private func loadMarkets() async {
        if let fetched = try? await session.api.supermarkets() {
            markets = fetched
        }
    }

    private func switchMarket(from active: UUID?, to picked: UUID?) async {
        do {
            if let picked {
                _ = try await session.api.updateSupermarket(id: picked, isActive: true)
            } else if let active {
                _ = try await session.api.updateSupermarket(id: active, isActive: false)
            }
            await loadMarkets()
            await store.sync()  // refetch: the list and /aisles now follow the new walk
        } catch {
            marketError = error.localizedDescription
        }
    }

    /// "milk 2 l" / "2 l milk" / "milk 2l" / "bin bags" → (name, qty?, unit?).
    /// Shared with the meal editor's side entry — see `QuantityParser`, which
    /// is where the glued-unit handling lives (#30).
    static func parseQuickAdd(_ text: String) -> (String, Double?, String?) {
        QuantityParser.parse(text)
    }
}

struct ShoppingItemRow: View {
    @Environment(ShoppingListStore.self) private var store
    let item: ListItem
    /// Basket rows sit outside their aisle section, so they carry the emoji.
    var showsAisle = false
    @State private var showDetail = false

    var body: some View {
        Button {
            withAnimation { store.toggleChecked(item) }
        } label: {
            HStack {
                Image(systemName: item.checked ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(item.checked ? .green : .secondary)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 4) {
                        if showsAisle {
                            Text(item.aisle)
                        }
                        Text(item.name)
                            .strikethrough(item.checked, color: .secondary)
                            .foregroundStyle(item.checked || item.excluded ? .secondary : .primary)
                        if item.excluded {
                            Image(systemName: "house.fill")
                                .font(.caption2)
                                .foregroundStyle(.indigo)
                        }
                        if !item.tier.badge.isEmpty {
                            Text(item.tier.badge).font(.caption2)  // ⭐ buy the good one · 💷 own-brand
                        }
                    }
                    if !item.neededBy.isEmpty {
                        Text("for \(item.neededBy.joined(separator: ", "))")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                Text(item.display)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
                Button {
                    showDetail = true
                } label: {
                    Image(systemName: "info.circle")
                        .foregroundStyle(.tint)
                }
                .buttonStyle(.borderless)  // keep the row tap = check-off
            }
            // A one-handed tap in a supermarket lands anywhere on the row, gaps
            // included — without this only the text and the circle count.
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .swipeActions(edge: .trailing) {
            // First action keeps the full swipe: "have it" is recoverable,
            // delete never is, so delete stays a deliberate tap.
            Button {
                store.markAlreadyHave(item)
            } label: {
                Label("Have it", systemImage: "house")
            }
            .tint(.indigo)
            if item.isAdhocOnly {
                Button(role: .destructive) {
                    store.deleteAdhoc(item)
                } label: {
                    Label("Delete", systemImage: "trash")
                }
            }
        }
        .sheet(isPresented: $showDetail) {
            ItemDetailSheet(item: item)
                .presentationDetents([.medium, .large])
        }
    }
}

/// The pre-shop staples check: just the staples, nothing else. Walk the
/// kitchen ticking through them — one tap puts a staple you're low on onto
/// the main list in its aisle; the rest stay hidden as usual.
struct StaplesCheckView: View {
    @Environment(ShoppingListStore.self) private var store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                if !store.stapleCheckItems.isEmpty {
                    Section {
                        Text("Anything you're low on, tap to add to this shop. The rest stay off the list.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }

                ForEach(store.stapleCheckSections, id: \.aisle) { section in
                    Section("\(section.aisle) \(section.label)") {
                        ForEach(section.entries) { entry in
                            StapleCheckRow(entry: entry)
                        }
                    }
                }

                if store.stapleCheckItems.isEmpty {
                    ContentUnavailableView(
                        "No staples to check",
                        systemImage: "cabinet",
                        description: Text("Mark ingredients as staples and they'll wait here instead of cluttering the list.")
                    )
                }
            }
            .navigationTitle("Staples check")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}

/// One staple, with no amount: whether it's in the cupboard is the whole
/// question, and the recipes' spoonfuls only cluttered it (Q28).
struct StapleCheckRow: View {
    @Environment(ShoppingListStore.self) private var store
    let entry: StapleCheckEntry

    var body: some View {
        let item = entry
        Button {
            store.setStapleNeeded(entry, !entry.isNeededStaple)
        } label: {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.name)
                    if item.isNeededStaple {
                        Text("on the list — tap if you have it after all")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    } else if !item.neededBy.isEmpty {
                        Text("for \(item.neededBy.joined(separator: ", "))")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                Image(systemName: item.isNeededStaple ? "checkmark.circle.fill" : "cart.badge.plus")
                    .foregroundStyle(item.isNeededStaple ? AnyShapeStyle(.green) : AnyShapeStyle(.tint))
            }
        }
        .buttonStyle(.plain)
    }
}

/// Why is this on the list? Every contribution with its amount, linking
/// through to the recipes that need it (guiding principle 3).
struct ItemDetailSheet: View {
    @Environment(ShoppingListStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    let item: ListItem

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack {
                        Text("\(item.aisle) \(item.aisleLabel)")
                        Spacer()
                        Text(item.display)
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                    }
                    if item.tier != .any || item.valueNote != nil {
                        VStack(alignment: .leading, spacing: 2) {
                            Label(
                                "\(item.tier.badge) \(item.tier.label)".trimmingCharacters(in: .whitespaces),
                                systemImage: "sterlingsign.circle"
                            )
                            if let note = item.valueNote, !note.isEmpty {
                                Text(note).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    NavigationLink {
                        IngredientEditorView(ingredientId: item.ingredientId)
                    } label: {
                        HStack {
                            Label("Edit aisle, staple & value", systemImage: "tag")
                            if item.isStaple {
                                Spacer()
                                Text("staple").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }

                Section("Needed by") {
                    ForEach(Array(item.sources.enumerated()), id: \.offset) { _, source in
                        sourceRow(source)
                    }
                    if item.sources.isEmpty {
                        Text("Nothing — added by hand.")
                            .foregroundStyle(.secondary)
                    }
                }

                Section {
                    Button {
                        store.toggleChecked(item)
                        dismiss()
                    } label: {
                        Label(item.checked ? "Un-check" : "Check off", systemImage: item.checked ? "circle" : "checkmark.circle")
                    }
                    if item.isAdhocOnly {
                        Button(role: .destructive) {
                            store.deleteAdhoc(item)
                            dismiss()
                        } label: {
                            Label("Delete from the list", systemImage: "trash")
                        }
                    }
                    if item.excluded {
                        Button {
                            store.putBack(item)
                            dismiss()
                        } label: {
                            Label("Put back on the list", systemImage: "arrow.uturn.backward")
                        }
                    } else {
                        Button {
                            store.markAlreadyHave(item)
                            dismiss()
                        } label: {
                            Label("Already have it", systemImage: "house")
                        }
                    }
                    if item.isNeededStaple {
                        Button {
                            store.unmarkStapleNeeded(item)
                            dismiss()
                        } label: {
                            Label("Have it after all — hide staple", systemImage: "cabinet")
                        }
                    }
                }
            }
            .navigationTitle(item.name)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }

    @ViewBuilder
    private func sourceRow(_ source: ItemSource) -> some View {
        let amount = ShoppingListStore.displayQuantity(source.quantity, item.unit)
        if source.adHoc {
            HStack {
                Label("Added by hand", systemImage: "plus.circle")
                Spacer()
                Text(amount).foregroundStyle(.secondary).monospacedDigit()
            }
        } else if let recipeId = source.recipeId {
            NavigationLink {
                RecipeDetailView(recipeId: recipeId)
            } label: {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(source.recipeTitle ?? "Recipe")
                        if let meal = source.mealName {
                            Text("in \(meal)").font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    Spacer()
                    Text(amount).foregroundStyle(.secondary).monospacedDigit()
                }
            }
        } else {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(source.mealName ?? "A meal")
                    Text("on the side").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Text(amount).foregroundStyle(.secondary).monospacedDigit()
            }
        }
    }
}
