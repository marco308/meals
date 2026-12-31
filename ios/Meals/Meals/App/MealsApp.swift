import SwiftUI

@main
struct MealsApp: App {
    @State private var launch = AppLaunch()

    var body: some Scene {
        WindowGroup {
            if let services = launch.services {
                RootView()
                    .environment(services.session)
                    .environment(services.planStore)
                    .environment(services.recipeStore)
                    .environment(services.listStore)
                    .environment(services.mealTimes)
            } else {
                KeychainWaitView(launch: launch)
            }
        }
        // Take a finished meal time off the Lock Screen and schedule the next
        // one, reading the plan fresh when there is signal (the cache if not).
        .backgroundTask(.appRefresh(MealTimes.refreshTaskIdentifier)) {
            await launch.refreshInBackground()
        }
    }
}

/// On screen only when the phone won't yet say who is signed in (`AppLaunch`).
/// Opening the app means the phone is unlocked, so the first try here nearly
/// always succeeds and this is never seen.
struct KeychainWaitView: View {
    @Environment(\.scenePhase) private var scenePhase
    let launch: AppLaunch
    @State private var tried = false

    var body: some View {
        Group {
            if tried {
                ContentUnavailableView {
                    Label("Can't read your sign-in", systemImage: "lock")
                } description: {
                    Text("This phone isn't giving Meals access to its saved data. Nothing has been lost. Try again, or restart the phone.")
                } actions: {
                    Button("Try again") { launch.open() }
                        .buttonStyle(.borderedProminent)
                    Button("Sign in again") { launch.openSignedOut() }
                }
            } else {
                Color.clear
            }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            guard phase == .active else { return }
            launch.open()
            tried = true
        }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.protectedDataDidBecomeAvailableNotification)) { _ in
            launch.open()
        }
    }
}

struct RootView: View {
    @Environment(Session.self) private var session
    @Environment(\.scenePhase) private var scenePhase
    @Environment(ShoppingListStore.self) private var listStore
    @Environment(PlanStore.self) private var planStore
    @Environment(MealTimes.self) private var mealTimes

    var body: some View {
        Group {
            // A build the server has cut off can't be trusted to render or
            // write anything correctly, so it gets one screen and no tabs.
            if case .required(let detail, let url) = session.upgrade {
                UpgradeRequiredView(detail: detail, upgradeURL: url)
            } else if session.isAuthenticated {
                MainTabView()
                    .task { await session.restore() }
                    .safeAreaInset(edge: .top) {
                        if case .available(let url) = session.upgrade {
                            UpgradeBanner(upgradeURL: url)
                        }
                    }
            } else {
                LoginView()
            }
        }
        .task { await session.checkClientCompatibility() }
        // Meal times on the Lock Screen follow the plan: a meal cooked, added
        // or removed (here or by anyone in the household) and a sign-out.
        .onChange(of: planStore.plan) { Task { await mealTimes.refresh() } }
        .onChange(of: session.isAuthenticated) { Task { await mealTimes.refresh() } }
        .task {
            // Signal back (walking out of the dead spot by the freezers):
            // send what was queued now, not on the next tap.
            for await _ in Connectivity.restored() {
                await refreshAndSync()
            }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            // Coming back to the foreground is the natural sync point for
            // anything queued while offline — and the natural moment to notice
            // that the server has moved on without us.
            if phase == .active {
                Task { await session.checkClientCompatibility() }
                Task { await refreshAndSync() }
                Task {
                    await mealTimes.refresh()
                    if session.isAuthenticated { await planStore.refresh() }
                }
            }
        }
    }

    /// Ask the server who we are, then send the queue as that. A household
    /// change made on another device (the lead removing us) has to reach the
    /// queue before the queue reaches the server.
    private func refreshAndSync() async {
        guard session.isAuthenticated else { return }
        await session.restore()
        await listStore.sync()
    }
}

struct MainTabView: View {
    var body: some View {
        TabView {
            PlanView()
                .tabItem { Label("Plan", systemImage: "list.bullet.rectangle") }
            // Meals and recipes are different things (a meal is what goes on
            // the plan: some recipes plus sides), so each gets its library.
            // Five tabs is the most an iPhone shows before "More", which is
            // why Ingredients lives in Settings.
            MealsView()
                .tabItem { Label("Meals", systemImage: "fork.knife") }
            RecipesView()
                .tabItem { Label("Recipes", systemImage: "book") }
            ShoppingListView()
                .tabItem { Label("Shopping", systemImage: "cart") }
            SettingsView()
                .tabItem { Label("Settings", systemImage: "gearshape") }
        }
    }
}
