import BackgroundTasks
import Foundation
import Observation

/// The session and the stores, wired to each other: everything the app holds
/// that reads or writes what is saved on the phone.
@MainActor
final class AppServices {
    let session: Session
    let planStore: PlanStore
    let recipeStore: RecipeStore
    let listStore: ShoppingListStore
    let mealTimes: MealTimes

    /// `stored` is what the keychain answered; see `AppLaunch`, which only
    /// builds this once it has.
    init(
        stored: CredentialLookup,
        credentials: any CredentialStore,
        defaults: UserDefaults = .standard,
        directory: URL? = nil,
        urlSession: URLSession = .shared
    ) {
        // Session first: it checks whether the app's data was already on the
        // device, before the stores below create the folder.
        let session = Session(defaults: defaults, credentials: credentials, stored: stored, urlSession: urlSession)
        let planStore = PlanStore(api: { session.api }, directory: directory)
        let recipeStore = RecipeStore(api: { session.api }, directory: directory)
        // A token the server no longer accepts signs the app out from the
        // queue's side too; the queue itself is kept for that account.
        let listStore = ShoppingListStore(
            api: { session.api }, directory: directory, onUnauthorized: { session.logOut() }
        )

        // Everything cached belongs to the account and household that fetched
        // it. The list's cache and queue carry an owner and sort themselves
        // out; the plan and recipe caches don't, so they go whenever the
        // account or household they were read under does.
        session.onAccountChange = { old, new in
            listStore.accountChanged(from: old, to: new)
            if !new.signedIn || (old.owner != nil && new.owner != old.owner) {
                planStore.clearCache()
                recipeStore.clearCache()
            }
        }
        session.onAccountDeleted = { owner in listStore.accountDeleted(owner) }
        session.announceAccountState()

        self.session = session
        self.planStore = planStore
        self.recipeStore = recipeStore
        self.listStore = listStore
        self.mealTimes = MealTimes(
            defaults: defaults, plan: { planStore.plan }, signedIn: { session.isAuthenticated }
        )
    }
}

/// Holds the app back until the phone will say who is signed in.
///
/// iOS can start the app in the background before the phone has been unlocked
/// since it was switched on, or (for a token saved by an older build) while it
/// is merely locked, and then the keychain refuses to answer. Taking that for
/// "signed out" would clear the plan and recipe caches and set the shopping
/// list's queue aside (#353). So nothing that touches saved data exists until
/// the keychain has answered: no store to load an empty queue it couldn't
/// read, and none to write one back.
@MainActor
@Observable
final class AppLaunch {
    private(set) var services: AppServices?

    @ObservationIgnored private let credentials: any CredentialStore
    @ObservationIgnored private let directory: URL
    @ObservationIgnored private let build: (CredentialLookup, any CredentialStore, URL) -> AppServices

    init(
        credentials: any CredentialStore = KeychainStore(),
        directory: URL = DiskCache<Plan>.defaultDirectory(),
        build: @escaping (CredentialLookup, any CredentialStore, URL) -> AppServices = {
            AppServices(stored: $0, credentials: $1, directory: $2)
        }
    ) {
        self.credentials = credentials
        self.directory = directory
        self.build = build
        open()
    }

    /// Start the app if the phone's storage can be read now; otherwise leave
    /// everything as it is for the next try.
    func open() {
        guard services == nil else { return }
        let stored = credentials.load()
        guard stored != .unavailable, savedDataIsReadable else { return }
        services = build(stored, credentials, directory)
    }

    /// The way past a keychain that never answers, chosen by the user: start
    /// signed out. The queue is held for its owner, as on any sign-out.
    func openSignedOut() {
        guard services == nil, savedDataIsReadable else { return }
        services = build(.missing, credentials, directory)
    }

    /// Files are locked until the first unlock too, and one that is there but
    /// can't be opened is not an empty one.
    private var savedDataIsReadable: Bool {
        let queue = directory.appending(path: "pending-ops.json")
        guard FileManager.default.fileExists(atPath: queue.path(percentEncoded: false)) else { return true }
        return (try? Data(contentsOf: queue)) != nil
    }

    /// The work of a background refresh. A phone too locked to do it is asked
    /// again later, or meal times would stop until the app is next opened.
    func refreshInBackground() async {
        open()
        guard let services else {
            let retry = BGAppRefreshTaskRequest(identifier: MealTimes.refreshTaskIdentifier)
            retry.earliestBeginDate = .now.addingTimeInterval(30 * 60)
            try? BGTaskScheduler.shared.submit(retry)
            return
        }
        await services.planStore.refresh()
        await services.mealTimes.refresh()
    }
}
