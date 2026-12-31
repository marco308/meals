import SwiftUI

/// Account, household and app information.
///
/// This is a tab rather than a menu item because two of the things on it —
/// account deletion and the privacy policy — are things App Review expects a
/// user to be able to find without hunting, and because "which server am I
/// even talking to?" is a question only this app makes people ask.
struct SettingsView: View {
    @Environment(Session.self) private var session

    @State private var showChangePassword = false
    @State private var showDeleteAccount = false
    @State private var showInvite = false

    var body: some View {
        NavigationStack {
            List {
                accountSection
                householdSection
                shoppingSection
                kitchenSection
                mealTimesSection
                aiSection
                serverSection
                aboutSection
                dangerSection
            }
            .navigationTitle("Settings")
            .sheet(isPresented: $showChangePassword) { ChangePasswordView() }
            .sheet(isPresented: $showInvite) { InviteSheet() }
            .sheet(isPresented: $showDeleteAccount) {
                DeleteAccountView()
            }
            .task { await session.restore() }
        }
    }

    private var accountSection: some View {
        Section("Account") {
            if let user = session.user {
                LabeledContent("Name", value: user.displayName)
                LabeledContent("Email", value: user.email)
            } else {
                // restore() is silent when offline, so this is "we haven't been
                // able to ask", not "you're signed out".
                Text("Signed in").foregroundStyle(.secondary)
            }
            Button {
                showChangePassword = true
            } label: {
                Label(
                    session.user?.confirmsWithPassword == false ? "Set a password…" : "Change password…",
                    systemImage: "key"
                )
            }
        }
    }

    private var householdSection: some View {
        // Headed like Account and Shopping either side of it, so the household
        // name reads as this group's "Name" rather than a row that repeats the
        // word the header already says.
        Section {
            if let name = session.user?.householdName {
                LabeledContent("Name", value: name)
            }
            // Inviting is the lead's (Q23), so it is hidden rather than shown
            // and refused for everybody else.
            if session.user?.leadsHousehold == true {
                Button {
                    showInvite = true
                } label: {
                    Label("Invite someone…", systemImage: "person.badge.plus")
                }
            }
            NavigationLink {
                HouseholdView()
            } label: {
                Label("Members", systemImage: "person.2")
            }
            NavigationLink {
                InvitesView()
            } label: {
                Label("Invites", systemImage: "envelope")
            }
        } header: {
            Text("Household")
        } footer: {
            Text(
                "Everyone in a household shares its recipes, plan and shopping list, and can change "
                    + "all of it. Who is in the household is the lead's to decide — the member it's "
                    + "billed to."
            )
        }
    }

    private var shoppingSection: some View {
        Section {
            NavigationLink {
                SupermarketsView()
            } label: {
                Label("Supermarkets & aisle order", systemImage: "storefront")
            }
        } header: {
            Text("Shopping")
        } footer: {
            Text(
                "Save the stores you shop at and arrange each one's aisles the way you "
                    + "meet them — the shopping list walks whichever store is picked."
            )
        }
    }

    private var kitchenSection: some View {
        Section {
            NavigationLink {
                IngredientsView()
            } label: {
                Label("Ingredients", systemImage: "carrot")
            }
        } footer: {
            Text("Every ingredient the household uses: its aisle, whether it's a staple, and whether the premium version is worth it.")
        }
    }

    private var mealTimesSection: some View {
        Section {
            NavigationLink {
                MealTimesView()
            } label: {
                Label("Meal times", systemImage: "clock")
            }
            NavigationLink {
                CookVoiceView()
            } label: {
                Label("Cook mode voice", systemImage: "speaker.wave.2")
            }
        } footer: {
            Text("What the plan offers for breakfast, lunch and dinner, on the Lock Screen while it's time, and the voice that reads a recipe's steps aloud.")
        }
    }

    private var aiSection: some View {
        Section {
            NavigationLink {
                APITokensView()
            } label: {
                Label("AI access", systemImage: "key")
            }
        } footer: {
            Text("Personal API tokens let an assistant drive this server on your behalf.")
        }
    }

    private var serverSection: some View {
        Section {
            LabeledContent("Server") {
                Text(session.serverURL)
                    .font(.callout.monospaced())
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
        } header: {
            Text("Server")
        } footer: {
            // Editable here would be a trap: the token in the keychain belongs
            // to *this* server, so moving would sign you out anyway.
            Text("Your data lives here, and nowhere else. Sign out to connect to a different server.")
        }
    }

    private var aboutSection: some View {
        Section("About") {
            LabeledContent("Version", value: ClientIdentity.displayVersion)
            Link(destination: AppLinks.privacy(server: session.serverURL)) {
                Label("Privacy policy", systemImage: "hand.raised")
            }
            Link(destination: AppLinks.support(server: session.serverURL)) {
                Label("Help & support", systemImage: "questionmark.circle")
            }
            Link(destination: AppLinks.credits(server: session.serverURL)) {
                Label("Credits", systemImage: "heart")
            }
            Link(destination: AppLinks.sourceCode) {
                Label("Source code", systemImage: "chevron.left.forwardslash.chevron.right")
            }
        }
    }

    /// Cached reads belong to the login that fetched them, so signing out
    /// clears them all, the shopping list's included (`MealsApp` hears it from
    /// the session). Changes queued offline and not yet sent are kept for this
    /// account's next sign-in, and never sent as anyone else.
    private var dangerSection: some View {
        Section {
            Button("Log out") {
                session.logOut()
            }
            Button("Delete account…", role: .destructive) { showDeleteAccount = true }
        }
    }
}

/// Mints an invite code and shows it once.
///
/// The code is the whole authorisation boundary — anyone holding it gets the
/// household's entire contents — so it reads like a password here: shown once,
/// never recoverable, with the consequence stated before the share button.
struct InviteSheet: View {
    @Environment(Session.self) private var session
    @Environment(\.dismiss) private var dismiss

    @State private var invite: InviteCreated?
    @State private var isWorking = false
    @State private var errorMessage: String?

    var body: some View {
        NavigationStack {
            Form {
                if let invite {
                    Section {
                        Text(invite.code)
                            .font(.system(.title, design: .monospaced, weight: .semibold))
                            .frame(maxWidth: .infinity, alignment: .center)
                            .textSelection(.enabled)
                            .padding(.vertical, 8)
                        ShareLink(item: shareText(invite.code)) {
                            Label("Share code", systemImage: "square.and.arrow.up")
                        }
                    } footer: {
                        Text(expiryFooter(invite))
                    }

                    Section {
                        Text(
                            "Anyone with this code can read and change everything in your household. "
                                + "Send it the way you'd send a password — and it isn't shown again."
                        )
                        .font(.callout)
                    }
                } else if let errorMessage {
                    Section {
                        Text(errorMessage).foregroundStyle(.red).font(.callout)
                        Button("Try again") { Task { await mint() } }
                    }
                } else {
                    Section {
                        HStack {
                            ProgressView()
                            Text("Creating a code…").foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .navigationTitle("Invite someone")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .task {
                // Only once: re-entering the task on a redraw would burn a
                // fresh single-use code every time.
                if invite == nil && !isWorking { await mint() }
            }
        }
    }

    private func expiryFooter(_ invite: InviteCreated) -> String {
        let lifetime = invite.expiryLabel.map { "Single use, expires \($0)." } ?? "Single use."
        return lifetime + " They enter it when creating their account, along with this server's address."
    }

    private func shareText(_ code: String) -> String {
        "Join my Meals household. Install Meals, set the server to \(session.serverURL), "
            + "create an account and enter this invite code: \(code)"
    }

    private func mint() async {
        isWorking = true
        errorMessage = nil
        defer { isWorking = false }
        do {
            invite = try await session.api.createInvite()
        } catch is CancellationError {
            // The screen was left; there is nobody to tell.
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
