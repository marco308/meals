# iOS build ledger

One row per `CFBundleVersion`, because a build that reaches TestFlight cannot
be recalled — the only way to undo one is to ship another. This is the answer
to "what have people actually got, and what is only on my laptop".

**App Store Connect is the source of truth**; this file is the readable copy.
Verify with the API rather than trusting a stale row. `altool` has no
`--list-builds` (it only uploads and lists *apps*), so ask the App Store
Connect API directly — `scripts/asc-builds.py` signs the ES256 JWT and prints
every build plus the version record's review state:

```bash
set -a; . ios/.env; set +a
uv run --with cryptography python ios/scripts/asc-builds.py
```

## The numbers diverged once — read this before bumping

`CFBundleVersion` and the build number App Store Connect shows are **back in
step as of build 19**, but they were not for builds 17–18: the build carrying
`CFBundleVersion: 17` is listed there as **build 18**, because a build numbered
17 that this repo did not produce got there first. Skipping 18 entirely closed
the gap — 19 uploaded as 19 and lists as 19.

What that leaves standing:

- **Never bump from the last row here.** Bump from what App Store Connect
  actually holds (step 1 below). That is how the gap opened, and skipping a
  number to close it is cheap — build numbers are free.
- **`current_ios_build` tracks `CFBundleVersion`, not the App Store Connect
  number** — it is compared against the number *inside* the installed app. For
  17 vs ASC-18 those differed; from 19 on they agree, but the rule stands.
- **Attach builds by id, not by number.** `ios/AppStore/` scripts identify the
  build by the delivery UUID `altool` prints, because matching on the number
  silently attached the wrong binary once already. The UUIDs are in the rows
  below from build 19 onward. Handily they *are* the App Store Connect build
  ids: attaching build 23 on 2026-08-06 resolved `filter[version]=23` to
  `c55cc542-33f6-4414-be75-2734f21c32e9`, the same UUID this file already had
  in its row. Cross-check the upload date against the row before attaching and
  the two identifiers confirm each other.

## 1.0 is closed: new builds need a higher marketing version

`CFBundleShortVersionString` was `1.0` for builds 16–23 and **must not be
again**. Once 1.0 went `READY_FOR_SALE` (2026-08-12) App Store Connect closed
its pre-release train, and an upload carrying 1.0 is refused twice over:

```
Validation failed (409) Invalid Pre-Release Train.
    The train version '1.0' is closed for new build submissions
Validation failed (409) This bundle is invalid. The value for key
    CFBundleShortVersionString [1.0] … must contain a higher version
    than that of the previously approved version [1.0]
```

Build 24 went up as **1.1**, which created that train, and **1.1 went `READY_FOR_SALE` on 2026-08-19**, so that train is closed too: build 27 opened **1.2**. What follows:

- **The train is made by the upload, not by a version record.** Builds 24, 25
  and 26 sat on the 1.1 train for weeks with no 1.1 record in App Store Connect
  at all, and TestFlight didn't need one — testers get the build regardless. A
  record only becomes necessary to *submit for review*, and creating it is a
  deliberate act, not a side effect of uploading. **The 1.1 record now exists**,
  created 2026-08-19 with build 26 attached and submitted.
- **Raise the marketing version whenever the current one has been released.**
  The old rule in `CLAUDE.md` ("must match the App Store version record") held
  only while 1.0 was pending; matching a *released* version is now the thing
  that fails.
- Builds 1–15 went up as `0.1` and can never attach to any of this.

## The ritual when you bump a build

`CFBundleVersion` in [Meals/project.yml](Meals/project.yml) is not the only
number involved. All four steps, in order:

1. Bump `CFBundleVersion` in `ios/Meals/project.yml` to one above the highest
   build in App Store Connect — **not** one above the last row here. Uploads
   have come from outside this repo before, which is exactly how the numbering
   diverged. Check with `ios/scripts/asc-builds.py` (see the top of this file).
2. Add a row below with status **Local**, and write what's in it.
3. `make ios-testflight`. When it lands, move the row to **TestFlight**.
4. Move `current_ios_build` in `backend/app/config.py` to match, and deploy.
   That number drives the app's soft upgrade nudge; if it lags, nobody is ever
   told a newer build exists. Leave `min_ios_build` at `0` unless a change
   genuinely can't be made backwards compatible — raising it hard-blocks every
   install below it.

## Status vocabulary

| Status | Means |
|---|---|
| **Local** | Built on a laptop. Nobody else has it. Freely rewritable. |
| **TestFlight** | Uploaded. Testers can install it. Cannot be recalled. |
| **In review** | Submitted to App Review, awaiting a verdict. |
| **Rejected** | App Review returned it with issues. Still attached; resubmittable. |
| **App Store** | Public. Cannot be recalled; only superseded. |

## Builds

| Build | Version | Uploaded | Status | What's in it |
|---:|---|---|---|---|
| 39 | 1.2 | 2026-12-30 | TestFlight | **A new list that keeps what you didn't get.** "Finish shop" in the shopping list's menu is now **New list**, and asks which kind: keep the unbought items (the basket goes to Previous shops, the rest stays, still attached to its meals) or start blank, which is what "Finish shop" did. Keep is offered only when some of the list is ticked and some isn't. The question now opens from the menu button. **Keeping needs a server with `POST /shopping-list/clear-basket`** (1.17+); an older one leaves the list alone and the app says so. Starting blank works against any server. PR [#361](https://github.com/marco308/meals/pull/361), same iOS source as `main` at `05c7471`. Delivery UUID `24e76215-b20a-4708-9000-a976ab389109`, uploaded 2026-12-30 14:27 UTC. On the 1.2 train, attached to no version record. |
| 38 | 1.2 | 2026-12-12 | TestFlight | **Drag a recipe's ingredients into a new order** (issue [#278](https://github.com/marco308/meals/issues/278)). On the recipe screen, touch and hold an ingredient and drag it; the drop saves at once, with no edit mode, and a tap still opens the ingredient. VoiceOver gets Move up / Move down actions. Lines go back exactly as written (spoons as spoons, scraped text kept), so only the order changes; a refusal puts back the last saved order. The web recipe page gained the same in PR [#310](https://github.com/marco308/meals/pull/310). No API change; any server can serve this build. Carries build 37's sign-in (PR #309, merged). Cut from `main` at `68e2c74` plus the iOS commit, built from the `ios-reorder-ingredients` branch, open when uploaded. Delivery UUID `a2526701-16ba-4d4d-b172-fa66ec3cb6ed`, uploaded 2026-12-12 08:09 UTC and VALID, listed in App Store Connect as build 38. On the 1.2 train, attached to no version record. |
| 37 | 1.2 | 2026-12-09 | TestFlight | **Continue with your server's sign-in** (issue [#286](https://github.com/marco308/meals/issues/286), decision Q33). Where the server's operator has connected an identity provider (`oidc_enabled` in `GET /client-config`), sign-in and register offer "Continue with <name>": the provider's page opens in an `ASWebAuthenticationSession`, and the trip is bound by a secret only this app holds, so it can't be finished anywhere else. In Register it carries the invite code or household name, as the web app's does. An account made that way has no password, so deleting it, setting a first password and leaving a household that would go with it all confirm by signing in at the provider again. Email and password are unchanged and always there. **Needs a server with app trips** (1.16+); against a server with single sign-on that predates app trips the button shows but the trip ends on the web app, and against anything older it doesn't show. Built from the `ios-sso` branch (PR [#309](https://github.com/marco308/meals/pull/309)), open when uploaded. Delivery UUID `6a5a5f50-3240-4a8f-9dd6-a5aaf865572f`, uploaded 2026-12-09 07:41 UTC. On the 1.2 train, attached to no version record. |
| 36 | 1.2 | 2026-10-26 | TestFlight | **Cook mode** (decision Q29, PR [#237](https://github.com/marco308/meals/pull/237)). "Cook it, step by step" on a recipe opens a full-screen view: one step at a time (swipe or Next/Back), the ingredients that step uses pinned under it with their amounts, the rest ticked off once an earlier step has used them, and the screen kept awake. Tap a step to hear it read in the best installed English voice (premium, then enhanced, then the phone's accent, as gymtrack's coach picks), with a picker, speed and "read each step" under Settings → Cook mode voice. Steps come from the server (matched by name, or written by the household's assistant with per-step amounts); "Ask my assistant" appears when the household has set one up on the web. **Needs a server with cook mode** (1.11+); against an older one recipes decode without steps and there is no Cook button. Cut from merged main at `4e40667`. Delivery UUID `7a863612-5d0b-4b70-bcca-c694fb979ae9`, uploaded 2026-10-26 00:14 UTC and VALID, listed in App Store Connect as build 36. The next server release moves `current_ios_build` to 36. |
| 35 | 1.2 | 2026-10-01 | TestFlight | **Freezer labels.** Where the server has a label printer and the household has saved its token (web Settings → Label printer), each freezer batch gets a **Label** swipe action (swipe left) that prints a label with the dish name, the date it was frozen and, for a meal or recipe batch, a QR code back to it. Putting something in the freezer gains a **Print a label** toggle. If the batch saves but its label fails, the sheet says so and its button becomes Done, so the batch can't be frozen twice. A successful print gives a haptic tap. Reads `can_print_labels` from `GET /freezer`, which is optional: against an older server, or one with no label printer, nothing shows. Built from the `marvin/freezer-label-printer-19c03c` branch (PR [#213](https://github.com/marco308/meals/pull/213)), open when uploaded. Delivery UUID `95be3417-7faa-4244-b6ae-5ba03b62ac4a`, uploaded 2026-10-01 07:58 UTC and VALID, listed in App Store Connect as build 35; the server release carrying PR #213 moves `current_ios_build` to 35. On the 1.2 train, attached to no version record. |
| 34 | 1.2 | 2026-09-28 | TestFlight | **A Meals tab.** Meals and recipes are different things (a meal is what goes on the plan: one or more recipes plus any sides), but until now a meal was only on screen while it was on the plan or while picking one to add, and that picker hid every meal already planned. The new tab lists every meal the household has, with its recipes, slot, cooked count and an "on the plan" mark; search covers meal names and the recipes inside them, a menu filters by slot, **+** makes a meal, a swipe right puts one on the plan and a swipe left deletes it. Tapping a meal opens the meal screen the plan already used, which from the library carries "Add to this week's plan" (starting a plan if there isn't one) instead of the plan actions. Reads come from the cached meal library, so it browses offline. **Ingredients moves from a tab into Settings**, because an iPhone shows five tabs before folding the rest into "More": the tabs are now Plan, Meals, Recipes, Shopping, Settings. iOS-only, no API change; any server can serve this build. Delivery UUID `471484ff-e30a-48dc-99a3-6a5cee111c9d`, uploaded 2026-09-28 21:18 UTC and VALID, listed in App Store Connect as build 34; server 1.7.8 moves `current_ios_build` to 34. On the 1.2 train, attached to no version record. |
| 33 | 1.2 | 2026-09-28 | TestFlight | Build 32's meal times on the Lock Screen together with build 31's plan-section order, from the merged tree: 32 was cut from a branch that predated 31, so a tester moving from 31 to 32 would have lost the order. Nothing else new. Delivery UUID `974d569a-0cdb-4d68-b9f1-123614bc3760`; server 1.7.7 moves `current_ios_build` to 33. |
| 32 | 1.2 | 2026-09-28 | TestFlight | **Meal times on the Lock Screen.** During breakfast (7–8am), lunch (12–1pm) and dinner (5:30–6:30pm) a Live Activity on the Lock Screen and in the Dynamic Island lists the plan's uncooked meals for that slot, and it follows the plan as meals are cooked, added or removed. A meal time with nothing planned stays quiet unless "Show when nothing's planned" is on. Settings → Meal times turns the whole thing or each meal off and moves the hours. On iOS 26+ each meal time is scheduled ahead and appears with the app closed (with an alert naming the options); on iOS 18–25 it appears when the app is opened during it. A background refresh takes a finished meal time down; if iOS doesn't run one, the activity reads "Over" until it does. Adds the `MealsWidgets` extension (`com.marcuslab.meals.widgets`), whose two version numbers must move with the app's. Delivery UUID `34d82148-4f14-4c66-8b74-a7a16da8b2ac`, uploaded 2026-09-28 08:35 UTC and VALID. Cut before build 31 merged, so it **lacks build 31's plan-section order**; build 33 carries both. |
| 31 | 1.2 | 2026-09-28 | TestFlight | **The plan's sections run in meal-of-the-day order**: Breakfast, Lunch, Dinner, Snack, Other, then anything a household made up, alphabetically. A meal that fills two slots sits between them ("Breakfast or lunch" after Breakfast). Earlier builds sorted the sections alphabetically, so a plan read Breakfast, Dinner, Lunch. The web app gained the same sections in server 1.7.6. iOS-only view change, no API change; any server can serve this build. Built from the `marvin/meal-category-order-consistency-d862e7` branch (PR [#198](https://github.com/marco308/meals/pull/198)), open when uploaded. Delivery UUID `3c73bdeb-15ab-4911-9b96-193aaa62b5f4`, uploaded 2026-09-28 08:33 UTC and VALID, listed in App Store Connect as build 31. On the 1.2 train, attached to no version record. |
| 30 | 1.2 | 2026-09-27 | TestFlight | **Sorts the list by the store you're standing in** (issue [#182](https://github.com/marco308/meals/issues/182), decision Q25). Open the shopping list inside a saved store that has a location and it walks *that* store's aisles, on this phone only, with a banner saying so ("At Sainsbury's Hove, sorted by its aisles") and an Undo that holds until you're somewhere else. The household's active store is untouched, so nobody else's list re-sorts. One location check when the list opens and on returning to it, "While Using" permission only, asked the first time the household has a located store; the position is compared on the phone with the cached stores and never sent, and matching works offline. A store's location is set in its editor by **finding it on the map** (Apple place search), the only way the app sets one, so App Store privacy keeps Location "not collected". **Needs a server with store locations** (PR [#183](https://github.com/marco308/meals/pull/183), merged 2026-09-27, live with the next release); against an older server stores never have a location and nothing changes. Built from the `marvin/182-ios-store-location` branch (PR [#184](https://github.com/marco308/meals/pull/184)), open when uploaded. Delivery UUID `0e0d1403-e2b2-479b-9934-16de22d3995c`, uploaded 2026-09-27 09:02 UTC and VALID, listed in App Store Connect as build 30. On the 1.2 train, attached to no version record. |
| 29 | 1.2 | 2026-09-26 | TestFlight | **Undo the last tick** on the shopping list, for a thumb that lands on the wrong row in the supermarket. A button at the top left of the list names the line it will put back ("↩ broccoli") and is greyed out when there is nothing to undo; each tap walks one tick further back. An undo is an ordinary queued un-tick, so it works offline, and it skips anything since un-ticked on this phone or another. The history lives in memory only, and finishing the shop or changing account clears it. iOS-only, no API change; any server can serve this build. Delivery UUID `87ae6ede-a4ea-4f0f-bd8a-8e062f87d434`, uploaded 2026-09-26 08:49 UTC and VALID, listed in App Store Connect as build 29. On the 1.2 train, attached to no version record. |
| 28 | 1.2 | 2026-09-26 | TestFlight | **The offline shopping list keeps what you typed, and only for you** (PR [#156](https://github.com/marco308/meals/pull/156)). Only a refusal the API itself wrote drops a queued change; a 5xx, 408, 429 or a proxy's page keeps it and retries with backoff, and a 401 signs out and keeps it. Quick add refuses what the server would before queueing it. The cache and queue carry their server, account and household, so another account's queue is held back rather than sent, and moving household clears the cache. The sign-in token is bound to the server that issued it. Huge amounts no longer crash the list, and Finish shop syncs before it archives. **Leaving a household you are the only member of asks for your password** (PR [#155](https://github.com/marco308/meals/pull/155)): the server has required it since 1.6.5, and build 27 has nowhere to type it. Delivery UUID `1f0d2802-a8e3-42bc-8f5e-9bfb070eeea6`, uploaded 2026-09-26 07:24 UTC and VALID, listed in App Store Connect as build 28. On the 1.2 train, attached to no version record. |
| 27 | **1.2** | 2026-09-03 | TestFlight | **The freezer** (decision Q24, PR [#139](https://github.com/marco308/meals/pull/139)). A Freezer screen off the Plan tab — a row at the top of the plan and an entry in its menu — lists what is in the freezer oldest batch first with the portions left of each; swipe right when you eat a portion (the batch goes when the last one does), swipe left to recount or take a whole batch out, and **+** puts a batch in from a meal, a recipe, or free text for food that never came through the plan. **The first build on the 1.2 train**: 1.1 went `READY_FOR_SALE` on 2026-08-19, so a build carrying 1.1 is a 409 exactly as 1.0 was. **Needs a server with `/freezer`** (released as 1.5.0); against an older server the screen shows the 404's sentence and everything else works. Delivery UUID `b079fa43-bf36-40e2-a60a-a9b9412fed20`, uploaded 2026-09-03 17:46 UTC and VALID. On the 1.2 train, attached to no version record. |
| 26 | 1.1 | 2026-08-19 | **App Store** | **Household admin** (issue [#52](https://github.com/marco308/meals/issues/52), decision Q23, PR [#80](https://github.com/marco308/meals/pull/80)). Settings → Household grows a **Members** screen: who is in the household, which of them is the **lead**, who admitted whom, and the actions — rename, hand the lead on, remove somebody, leave, and **join another household with a code**. The last one is new to the app and to the API: until now a code could only be spent while registering, so leaving a household was a one-way door out of a working account. Inviting and revoking are now the lead's, so those controls are hidden for everybody else rather than shown and refused. The register screen can finally **name the household it creates**, which the API has accepted since Q19 and no build ever sent. **Built from the `marvin/household-admin` branch, not from `main`** — PR #80 was open, not merged, when this was archived. **Needs a server with Q23** for the Members screen and for joining by code; against an older server it degrades rather than breaks — a missing `household_lead_user_id` means "this server has no lead", so the invite button keeps working exactly as it does today, and the Members screen says the server is too old instead of showing a 404. Delivery UUID `1870c6fa-a7d3-4ffe-9cdc-651df26add7b`, uploaded 2026-08-18 12:44 UTC and VALID, listed in App Store Connect as build 26 so `CFBundleVersion` and the ASC number stay in step. On the 1.1 train with builds 24 and 25. **Submitted to App Review 2026-08-19** as version 1.1 (record `8032f408-9848-4728-b81b-12a78b2b7418`, submission `a19ee4a7-7427-43db-bc50-153254d6b9fa`), carrying everything since 1.0/build 23 — portions and fractional scales from 24, un-cook and the login fixes from 25, household admin from this build. Screenshots are 1.0's, inherited: they show none of the new screens, which App Review does not require but a store page arguably does. The Apple Review account was re-provisioned that morning with a fresh password, because Q23 had left `provision.py` making leaderless households (PR [#83](https://github.com/marco308/meals/pull/83)) — the reviewer would have been shown an Invite button the server then refused. |
| 25 | 1.1 | 2026-08-17 | TestFlight | **Un-cook** (issue #51) and the **login screen fixes** reported from a real device. Swiping a plan meal is now a toggle — cook it, swipe again to take it back — and **full swipe is on** for the first time, since it was only ever disabled for want of an undo; both detail screens gain "Not cooked after all". The login screen: "Log in" is a real filled button rather than centred text that read as a label (and whose centring pushed the row separator's inset to mid-screen, which is how it got reported), the server URL shrinks to fit instead of truncating mid-host at accessibility text sizes, and the "How do I get a server?" link stops wrapping its text under its own icon. Settings gains the header and icon its groups were inconsistent about. Delivery UUID `1bbeafe6-49fb-4f21-abb7-aad2c90c5a99`, uploaded 2026-08-17 21:14 UTC and VALID, listed as build 25 so the numbering stays in step. On the 1.1 train with build 24, attached to no version record. **Needs a server with un-cook** — `DELETE /plans/{id}/meals/{plan_meal_id}/cooked`, deployed 2026-08-17 — for that one gesture; everything else works against any server. |
| 24 | **1.1** | 2026-08-17 | TestFlight | **The first build on the 1.1 train** — see [1.0 is closed](#10-is-closed-new-builds-need-a-higher-marketing-version) below; uploading it as 1.0 is a 409. Delivery UUID `d8c88125-be79-4820-b1ac-79e5e18d95a7`, uploaded 2026-08-17 19:48 UTC and VALID, listed as build 24 so `CFBundleVersion` and the ASC number stay in step. TestFlight only: **there is no 1.1 version record yet**, so it is attached to nothing and submitting it means creating that record first. Contents: **cooking for a number of people** (issue #53) and the **hidden "Forgot password?"** (issue #49, PR #64, written for build 23 but never uploaded). The meal editor asks in portions when a recipe says how many it serves — "Serves 6 — ×1.5" — and in multiples when it doesn't; either way **fractional scales are now reachable**, so halving a recipe works, which the old whole-numbers-1-to-10 stepper could not express. A single-recipe meal opens the recipe screen rather than the meal screen, so its scaling used to be invisible: that screen now carries "This meal — ×1.5 — serves 6". The login screen hides the reset button on a server with no SMTP configured, reading `password_reset_enabled` from `/client-config`. **Any server can serve this build**: the app converts portions to a multiple itself rather than sending the new `servings` field, precisely so an older self-hosted server can't ignore the key and silently save ×1, and the flag it reads is optional (absent means "assume it works"). |
| 23 | 1.0 | 2026-08-05 | **App Store** | **The first build ever to reach the public**, approved 2026-08-12 00:12 UTC. **Rename by tapping the ingredient's name** (PR #41). The editor's name row now opens the fold-aware rename alert directly, with a pencil glyph as the affordance; the "Rename…" button at the foot of the screen is gone, and the merge section's footer teaches the tap. Rename itself is unchanged from build 22. iOS-only view change, no API change; any server can serve this build. Delivery UUID `c55cc542-33f6-4414-be75-2734f21c32e9`, uploaded 2026-08-05 07:43 UTC and VALID. Attached to the 1.0 record on 2026-08-06, replacing ASC-18. |
| 22 | 1.0 | 2026-08-04 | TestFlight | **Ingredient rename**, as sugar over create-and-merge (Q21): "Rename…" in the ingredient editor resolves what the typed name folds to — same row explains itself, an existing row asks before merging (its curation wins), a free name is created carrying this row's curation and the old row folds in. The editor hands over to the survivor, so further edits land on the right row. No API change; any server can serve this build. Delivery UUID `6e78a7cf-e78e-4e05-8752-ef98fd8baadc`, uploaded 2026-08-04 21:14 UTC. TestFlight only: it is **not** attached to the 1.0 review, which still carries ASC-18. |
| 21 | 1.0 | 2026-08-04 | TestFlight | **The web app's features, ported** (PR #39). New Ingredients tab: the catalogue with search, staples/verdict filters, name/aisle/verdict sorting, delete, the duplicates sweep (Q21) and manual merge from the ingredient editor. Settings grows Supermarkets & aisle order (save stores, drag their walks, pick the active one — Q2), an invites list with revoke, and AI access (mint/reveal-once/revoke API tokens). Shopping list: "sorting aisles for" switcher in the menu, Previous shops, and offline-queued delete for ad-hoc lines. Plan: rename, and past plans open read-only. Recipes: tag and under-30-min filters; meal-library rows in the add sheet gain edit/delete. All additive against the API — any server can serve this build. Delivery UUID `d294f722-8e5d-4340-9f34-4c99805affe4`, uploaded 2026-08-04 19:21 UTC. TestFlight only: it is **not** attached to the 1.0 review, which still carries ASC-18. |
| 20 | 1.0 | 2026-07-30 | TestFlight | **"Add to this week's plan" works with no active plan.** From a recipe, that tap said "Added to plan" and did nothing whenever the household had no plan: `PlanStore.addMeal` returned early on a nil plan while the recipe screen showed its success alert regardless, leaving an orphan meal in the library and nothing on the shopping list. It now resolves the plan from the server and starts one, labelled "This week's options", when there genuinely isn't one; the alert names the plan, and a real failure gets an error instead of a false success. Also fixes the same dead tap when a plan did exist but the Plan tab hadn't been opened yet that session. Only iOS changed, so any server can serve this build. Delivery UUID `ee327728-3b3b-4d98-966a-bd7fa2312f88`, uploaded 2026-07-30 07:55 UTC and VALID, listed in App Store Connect as 20, so `CFBundleVersion` and the ASC number stay in step. TestFlight only: it is **not** attached to the 1.0 review, which still carries ASC-18. |
| 19 | 1.0 | 2026-07-29 | TestFlight | **Shopping list: checked-off items leave the aisle.** Ticking something off used to leave it in place with a strikethrough, so the aisle you were standing in kept showing what was already in the trolley. It now drops out of the list into a collapsed "In the basket (N)" section at the foot of it, and one tap there puts it back in its aisle. The "Show checked-off" menu toggle is gone, replaced by that section. Also: the whole row is tappable now (the gap between the name and the quantity used to be dead space), and check-offs animate out. **18 is taken in App Store Connect, so this is 19, not 18** — the `CFBundleVersion`/ASC divergence closes here: it uploaded as 19 and App Store Connect lists it as 19. Delivery UUID `a9d80ccf-84a5-4089-91a4-023adfa9e39d`. TestFlight only — it is **not** attached to the 1.0 review, which still carries ASC-18. |
| 17 → **ASC 18** | 1.0 | 2026-07-27 | **Rejected** | **The first genuinely iPhone-only build**, submitted to App Review 2026-07-27 19:35 UTC, **rejected 2026-08-06 under guideline 2.1(a)** — see [The 2.1(a) rejection](#the-21a-rejection) below. Nothing was wrong with this binary. Builds up to here all shipped `UIDeviceFamily = [1, 2]`: `TARGETED_DEVICE_FAMILY: "1"` was set at the *project* level in `project.yml`, and xcodegen writes `"1,2"` onto every iOS target, which wins. So the app claimed iPad support it was never designed or tested for. App Store Connect noticed, and demanded 13" iPad screenshots. **Its `CFBundleVersion` is 17 but App Store Connect lists it as build 18** — see the numbering note below. |
| — (ASC 17) | 1.0 | 2026-07-26 | TestFlight | **Not built from this repo**, and not accounted for here: it appeared six minutes after build 16 and matches no upload recorded in this session. It predates the iPad fix, so treat it as iPhone+iPad and do not submit it. |
| 16 | 1.0 | 2026-07-26 | TestFlight | First build aimed at App Review, and the first at version 1.0 — so the first that can attach to the App Store record at all. Superseded before submission; **claims iPad support**. Defaults to `https://meals.marcuslab.uk` instead of localhost; login screen explains the server field and self-hosting; account settings (password, sign-out, delete) moved into a Settings screen reachable from every tab; marketing version raised 0.1 → 1.0 so the build can attach to the 1.0 App Store record. |
| 15 | 0.1 | 2026-07-25 | TestFlight | Password reset and account deletion flows in the app (decision Q20). |
| 14 | 0.1 | 2026-07-25 | TestFlight | Invite-code field on the register screen, so a second household member can join without going through the API by hand (Q19). |
| 13 | 0.1 | 2026-07-25 | TestFlight | Not recorded at the time — reconstructed from the upload date only. |
| 12 | 0.1 | 2026-07-25 | TestFlight | Not recorded at the time. |
| 11 | 0.1 | 2026-07-25 | TestFlight | Not recorded at the time. Around here: recipe photos, recipe editing, per-meal scaling, offline reads, and the client version gate. |
| 6 | 0.1 | 2026-07-25 | TestFlight | Premium/budget ingredient verdicts (Q17). |
| 5 | 0.1 | 2026-07-25 | TestFlight | Staple glyph sizing; fixed orphaned plan rows on meal delete. |
| 4 | 0.1 | 2026-07-25 | TestFlight | Recipe usage counts, deletes, meal editing, staple markers. |
| 2 | 0.1 | 2026-07-24 | TestFlight | Change-your-own-password flow. |
| 1 | 0.1 | 2026-07-24 | TestFlight | First upload — icon, export options, and the `make ios-testflight` path. |

Builds 3, 7, 8, 9 and 10 don't exist in App Store Connect. The commit
"iOS: set the build counter clear of App Store Connect" suggests the counter was
jumped past numbers already taken there, which is also why step 1 above says to
check App Store Connect rather than this file.

Rows above build 14 are reconstructed from upload dates and commit history —
this ledger did not exist yet, which is the reason it does now. Treat build 14
onwards as recorded, and anything earlier as best effort.

## App Store status

| | |
|---|---|
| App record | `com.marcuslab.meals`, App Store Connect app id `6794266229` |
| Registered name | **Yet Another Meal Planner** — the rename landed; App Review's correspondence uses it (see [AppStore/metadata.md](AppStore/metadata.md)) |
| Version record | **1.1, `READY_FOR_SALE`, build 26** — approved 2026-08-19 (record created 2026-08-19 07:02 UTC). 1.0 (build 23) is the previous release. **1.2 exists as a TestFlight train from build 27, not a version**, so nothing needs reviewing until someone creates the 1.2 record and submits it. |
| Review submission | `46eacb99-2954-48bb-8bc3-948fc2cbf703`, submitted 2026-08-06 21:27 UTC, `COMPLETE`. The rejected one, `556775c4-…`, is `COMPLETE` too. |
| Review notes | Filled in 2026-08-06 from [AppStore/review-notes.md](AppStore/review-notes.md), 1784 chars. They were `null` for the whole first review. |
| Ever submitted? | Twice — 2026-07-27 19:35 UTC, rejected 2026-08-06 08:19 UTC; resubmitted 2026-08-06 21:27 UTC and approved. |
| **The app is public** | Build 23 is on the App Store. It sat `WAITING_FOR_REVIEW` for five days, then went from *In Review* (23:59:31) to *Ready for Distribution* (00:12:42) in **thirteen minutes**. Queue time is the variable here, not review time. |

**What is public is build 23, so everything through it is shipped**: the
Ingredients tab and duplicate sweep, supermarkets and aisle order, invites and
AI tokens, the basket section on the shopping list, plan rename, and
tap-to-rename. Builds 19–22 never needed their own submission; attaching the
newest build to the version record carried all of them at once.

**Server changes do not need any of this.** The app is a client for a REST API,
so a backend deploy reaches every install immediately — no build, no review, no
version record. The two fixes that came out of the rejection, the connection
pool and the rate limiter, went live that way and are already in every user's
hands. Only a change to the Swift in `ios/Meals/Meals` needs a new build, and
only a new build needs a new App Store version.

### The 2.1(a) rejection

Rejected 2026-08-06 for *Performance — App Completeness*, on one sentence:
"an error message is displayed when attempting to log in". Reviewed on an
**iPad Air 11-inch (M3), iPadOS 26.6** — an iPhone-only app runs there in
compatibility mode, and Apple reviews it there anyway.

**It was not an app bug, and not an iPad bug. It was the server.** The reviewer's
session is in the API log in full:

```
08:16:22 GET  /client-config      200
08:16:23 POST /auth/login         500   asyncpg ConnectionDoesNotExistError
08:19:08 rejection email
```

`create_async_engine` was built with no `pool_pre_ping` and no `pool_recycle`,
so the pool held Postgres connections that the overlay network had already
dropped. The first request to check one out died; `/client-config` survived a
second earlier only because it touches no database. Traffic is low enough that
"the first request after a quiet spell" is a real category of user, and on that
morning it was App Review. Four 500s in the preceding 24 hours, all the same
fault, all first-of-the-morning. `/healthz` touches no database either, so the
container healthcheck — the same one that gates the zero-downtime rollout —
was green throughout.

Fixed in `backend/app/database.py`; verified both ways against real Postgres by
killing the pooled connections with `pg_terminate_backend` and retrying the
login (500 before, 200 after). The binary needed no change, though build 23 was
attached anyway, being better in every way and free.

Deployed, replied to in Resolution Center, and **resubmitted 2026-08-06 21:27
UTC** as submission `46eacb99-2954-48bb-8bc3-948fc2cbf703`.

**Resubmitting through the API takes one step the docs don't lead with.** A
rejected submission still *owns* the version, so `POST /v1/reviewSubmissionItems`
returns 409 `ITEM_PART_OF_ANOTHER_SUBMISSION`, and `DELETE`-ing the item out of
it returns 409 too while it sits in `UNRESOLVED_ISSUES`. The way through is to
cancel the old submission — `PATCH /v1/reviewSubmissions/<old>` with
`{"canceled": true}` — which is what the web UI's "Submit for Review" does
behind the glass. That is **asynchronous**: it answers 200 with state
`CANCELING` and the version stays locked until it reaches `COMPLETE`, so poll
before adding the item rather than assuming the 200 finished the job.

Two things this exposed that are worth fixing on their own schedule:

- **App Review notes were never submitted.** `appStoreReviewDetail.notes` is
  `null` on the 1.0 record, so the whole block in
  [AppStore/review-notes.md](AppStore/review-notes.md) — self-hosting, where
  account deletion lives, why 4.8 doesn't apply — never reached a reviewer.
- **The auth rate limit is a single global bucket.** `deps.auth_rate_limit`
  keys on `request.client.host`, and uvicorn only trusts forwarded headers from
  `127.0.0.1` while Traefik connects from the overlay. So every client on the
  server shares one 10/min allowance, and one person retrying a password can
  lock everyone out of logging in. Not what caused this rejection, but it is
  the same shape of thing.

The 1.0 listing metadata — name, subtitle, categories, age rating, description,
keywords, URLs, screenshots, copyright, content rights — was set through the
App Store Connect API and is reproducible from
[AppStore/metadata.md](AppStore/metadata.md). Two things the API key can't
reach, and which have to be done in the web UI: **App Privacy** and
**Pricing**.
