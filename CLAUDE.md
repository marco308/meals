# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
make dev          # full stack in Docker (Postgres + API on :8000, remote MCP on :8100)
make up           # alias of dev — the self-hosting spelling the marketing site advertises
make run          # API locally on SQLite, no Docker, with --reload
make seed         # load demo data through the public API against a running server (idempotent)
make test         # backend (pytest + coverage) then mcp tests — no Docker, no network
make test-fast    # same without coverage
make lint / fmt   # ruff check + format (backend and mcp)
make migration m="add foo"   # autogenerate an Alembic revision
make migrate      # alembic upgrade head
make deploy       # rsync + build + `docker stack deploy` on the homelab swarm
```

Single test / subset (from `backend/` or `mcp/`, both use `uv`):

```bash
cd backend && uv run pytest tests/integration/test_shopping_list.py::test_name -q
```

iOS (needs Xcode + XcodeGen; `Meals.xcodeproj` is generated, never hand-edited):

```bash
make ios-build    # xcodegen generate + xcodebuild for the iPhone simulator
make ios-test     # XCTest suite
make ios-screenshots  # App Store screenshot set: throwaway API + throwaway simulator
make ios-testflight   # archive, export, upload (App Store Connect API key in ~/.appstoreconnect)
```

## Architecture

Monorepo with one API and three clients. **The REST API is the only thing that
touches the database** — the iOS app and any AI use the same endpoints, which
is what keeps the API complete and the views consistent.

| Path | Role |
|---|---|
| `backend/` | FastAPI + async SQLAlchemy 2.0 + Alembic. Postgres in Docker; SQLite for `make run` and all tests |
| `web/` | Web app served by the backend at `/app` (StaticFiles mount in `app/main.py`). No build step: hand-written HTML/CSS + ES modules, same-origin with the API, no external requests |
| `ios/Meals/` | SwiftUI app (Swift 6, strict concurrency). Offline-first shopping list |
| `mcp/` | MCP server: a thin task-level wrapper over the REST API, no DB access. Its own image **and** a path dependency of the backend, which serves it at `/mcp` (`app/mcp_mount.py`) so one container is the whole product |
| `skill/` | `SKILL.md` + `prompt-pack.md` — served live by the backend at `/skill` and `/prompt-pack` |
| `integrations/` | Third-party glue that talks to the public API and ships nothing into the image. `node-red/` drains an Alexa shopping list into the list via `POST /shopping-list/items`. Published as a worked example, so it must stay free of anything host-specific — see its README before adding another |
| `backup/` | The nightly `pg_dump` sidecar (image + scripts) and the restore procedure. Shipped in `docker-compose.yml`, so the reference deployment backs itself up |
| `planning/` | The **decisions log** (`04-open-questions.md`) that code comments cite as Q1–Q30, kept live. The rest is the original plan, kept as history, not a roadmap |
| `docs/` | Public marketing site for **YAMP** (GitHub Pages: hand-written HTML + CSS plus real screenshots from `make ios-screenshots`, no build step, no external requests). Strategy in `planning/06-marketing.md`; public name is YAMP but code identifiers and the `X-Meals-Client` header never change |

Backend layering: `routers/` (HTTP + auth + commit boundaries) → `services/`
(domain logic, session-scoped, `flush` not `commit`) → `models/` (SQLAlchemy).
`serializers.py` is the single model→schema conversion layer; `schemas/` holds
Pydantic I/O only. Auth is `CurrentUser`/`DbSession` annotated dependencies
from `deps.py`; every query filters on `user.household_id`.

Logging is `app/observability.py` and nothing else: stdout only, JSON in
production, one access line per request (its middleware is registered **last**
in `main.py` so it wraps everything, and it is also the last-resort 500
handler — every response carries `X-Request-ID`). Don't add per-request log
lines elsewhere; for the handful of moments worth finding by name
(registration, deletion, ingest outcome…) call `log_event(...)` with ids and
enums as fields — never emails, tokens, URLs, or other personal data, which is
a promise `/privacy` makes. `/healthz` and `/metrics` 2xx/3xx are deliberately
not logged or counted (they exist to be polled). The promise covers what
libraries log too: `setup_logging` holds `httpx`/`httpcore` (full URLs at INFO)
and `aiosqlite` (bound values at DEBUG) at WARNING, and the engine is built with
`hide_parameters`, because the 500 handler logs a failed statement's traceback.
A caught exception's *text* is not a safe field either (a relay's refusal
quotes the address it refused): log its class.
`tests/integration/test_log_privacy.py` renders every record in both formats
and looks for an address or a URL.

Metrics are the same story's numbers (`app/metrics.py`): `log_event` already
increments `meals_events_total`, and the request middleware feeds the request
counter/histogram — with route *template* labels only, never raw paths.
`GET /metrics` serves the registry behind `METRICS_TOKEN` (404 when unset;
the endpoint shares the public host). Naming an event is all the
instrumentation a new feature usually needs.

### Domain invariants worth knowing before editing

- **Household scoping.** All data hangs off a `Household` (Q16), and since
  **Q19 a server holds many of them**: `POST /auth/register` creates a new,
  empty household, and joining an existing one needs a single-use invite code
  from `POST /auth/invites`. `household_id` is therefore the *only* thing
  standing between one family's shopping list and another's — a query that
  forgets it is a data breach, not a bug. There are no per-user permissions
  inside a household: everyone in it can do everything to the *food*. Who is in
  it is the lead's, and only that — see the next bullet.
  `REGISTRATION_ENABLED=false` blocks new *households* but still honours
  invites, so a closed server can admit the people it chose.
- **The lead** (Q23, amending Q19). `households.lead_user_id` names the member a
  household is billed to, and they are the only one who may invite, revoke an
  invite, remove a member or rename the household. That is the whole of the
  difference: they have no more power over recipes, plans, lists or ingredients
  than anyone else, and a new feature does **not** get gated on them unless
  money is involved. Every household has exactly one at all times — set at
  registration, handed on with `PATCH /auth/household`, and passed to the
  longest-standing member if a lead deletes their account. **Leaving is not
  gated**: `DELETE /auth/household/members/{id}` with your own id is anyone's,
  and it is the same endpoint the lead uses to remove somebody, because they are
  one act with two callers. The one thing that gates it is money: a member whose
  card pays for a subscription that will renew may not leave, be removed, hand
  on the lead, redeem an invite elsewhere or delete their account until it is
  cancelled, and the 409 says so (`_refuse_while_charging` in `routers/auth.py`).
  Leaving, removal and `POST /auth/invites/redeem` all
  funnel into `move_user_to_household` in `services/accounts.py`, which moves
  `household_id` and collects the vacated household if nobody is left in it —
  only redeeming can reach that branch, which is why only it takes `force`, and
  why it asks for the caller's `password` whenever it would collect: that is the
  deletion `DELETE /auth/me` confirms with one. The move takes `may_collect` and
  raises `WouldEmptyHousehold` rather than collect without it, because the
  router's member count can go stale before the move. The move also withdraws the
  mover's unused invites (`withdraw_invites`), as do handing over and deleting
  an account, because an invite speaks for the lead who issued it. A code is
  spent by `_claim_invite`, one conditional `UPDATE … WHERE accepted_at IS NULL`
  in the same transaction as the account or move it pays for. Never a read
  followed by a write, which lets every request that read it first through.
  Anything that adds or removes a member, or acts on a count of them, first
  takes `accounts.lock_households` (or `lock_membership`, #325), before its
  first write and after any bcrypt: without it somebody can join between "is
  anybody left?" and the delete, and be deleted too.
- **Account lifecycle** (Q20, `services/accounts.py`). Deleting the last member
  of a household deletes the household's data; deleting anyone else deletes only
  them. The order of deletes is load-bearing — `household_id` columns carry no
  `ondelete`, so it is done explicitly in code rather than left to cascades, and
  it must behave the same on SQLite and Postgres. Password-reset tokens share the
  `auth_tokens` table under `kind="reset"` and **must never authenticate**:
  `deps.AUTHENTICATING_KINDS` is an allow-list, and a reset code hashes to the
  same value the bearer path computes once its separators are stripped. That
  is also why `AuthToken.kind` has no default. `hash_password` and
  `verify_password` are async (bcrypt on a worker thread, off the event loop)
  and must be awaited: an un-awaited check is a coroutine, which is truthy, and
  `tests/unit/test_security.py` lints every call for it. A login for an unknown
  address still pays for a check (`verify_password(pw, None)`), and the reset
  request answers before it looks anybody up, so neither timing is an oracle.
- **Opening registration** (Q26, #122). Three guards, all worth having on any
  server that leaves registration open. **Verification**: where SMTP is
  configured, registering emails a `kind="verify"` code; it is redeemed signed
  in (`POST /auth/verify-email`), counts only for its own account, and is not
  in `AUTHENTICATING_KINDS`. `User.email_verification_pending` is false on a
  server that cannot send, because nobody there could ever verify. An
  unverified account is refused (`deps.require_verified_email`, 403) only for
  what reaches outward, inviting and fetching a URL; don't gate anything that
  stays in the household on it. A resend expires the old code rather than
  deleting it, because those rows are the count `EMAIL_VERIFICATION_MAX_SENDS`
  caps (#253). Since that address may be a stranger's, no mail to an unverified
  address carries caller-chosen text (`mailer.greeting`, the household name in
  reaping and dunning), and any that does is flattened by `mailer.mail_text`.
  A reset code is not re-minted within a minute of a live one (`RESET_COOLDOWN`,
  after the 202). **Signup rate**: `deps.charge_signup`, per IP per
  hour, charged after every other refusal and only for a registration that
  starts a household, never an invited one. **Reaping**
  (`services/reaping.py`, `python -m app.reaping` from cron): off unless
  `REAP_ABANDONED_AFTER_DAYS` is set, only a one-member household with nothing
  anybody made in it and no money ever involved, only after a warning email
  that actually went (marked once, never on a relay failure), and a sign-in
  clears it: every session is made by `routers/auth.open_session`, which calls
  `accounts.came_back`, and so does any request with a token somebody still
  had, because signing out deletes the token that would have shown it (#328).
  Each deletion re-checks everything under the household's lock. Keep the emptiness test stricter than `household_has_content`: an
  empty active list is made by merely opening the app.
- **OAuth for `/mcp` is the API's, and off by default** (Q27, #8,
  `routers/oauth.py` over `services/oauth.py`). `OAUTH_ENABLED` makes the API
  the authorization server for its own `/mcp` and nothing else; off, every
  `/oauth/*` and `/.well-known/oauth-*` route 404s. An access token is
  `kind="oauth"` (the one kind Q27 added to `AUTHENTICATING_KINDS`), a refresh
  token `kind="oauth_refresh"` (never a bearer), and the code lives on the
  `oauth_grants` row, never in `auth_tokens`. No client table: a Client ID
  Metadata Document is fetched under ingestion's public-address guard and
  cached in memory, and a dynamic registration is encoded into its own client
  id, because open registration vouches for nothing and a table of it would
  only need capping. The rules each have a test in `test_oauth.py`: exact
  redirect URIs (only a loopback *port* may vary), S256 only, single-use
  two-minute codes whose replay revokes the grant, the password on every
  consent, `resource` bound to this origin's `/mcp`, and a refresh token
  rotated on every use, with `client_id` required. A spent refresh token is
  kept as an `oauth_refresh_spent` tombstone until its own expiry, and
  presenting it again revokes the grant like a replayed code (after a few
  seconds' grace for a client retrying a lost answer). A client is whatever
  anybody invents, so a refusal of the request itself is shown on the page
  and never redirected; only Cancel sends `error=` back. Client names lose
  every invisible character and stop at 40, and a redirect URI may hold no
  backslash, whitespace or control character. Changing or resetting a password calls
  `oauth.revoke_grants`; account deletion takes grants with the user. API
  tokens are untouched by all of it. "This origin" is `routers/skill.base_url`,
  which is `PUBLIC_URL` when set and the forwarded headers otherwise (#252):
  build any URL that leaves for somebody else (issuer, checkout return,
  skill) through it, never from `request.url`, and serve it `no-store`.
- **Signing in through the operator's identity provider is a front door, not a
  credential** (Q33, #93, `routers/oidc.py` over `services/oidc.py`). Off
  unless `OIDC_ISSUER` and `OIDC_CLIENT_ID` are set (every `/auth/oidc/*` 404s);
  on, a trip ends in the same `kind="session"` token `POST /auth/login` mints,
  so nothing downstream changes and `AUTHENTICATING_KINDS` must not grow for
  it. Identity is `user_identities (issuer, subject)`, **never an email
  match**: a first sign-in is a registration (Q19's household rules, the signup
  rate, the ceilings), an address that already has an account is refused, and
  linking happens only from a signed-in session. A trip is an `oidc_flows` row
  bound to the browser by a cookie hash, and the callback hands back a one-time
  handoff, never a token in a URL. `users.password_hash` is nullable: what a
  password confirms is confirmed for a passwordless account by
  `deps.signed_in_recently` (a session a `reauth` trip minted in the last ten
  minutes, `auth_tokens.confirmed_at`; the trip is refused unless the ID
  token's `auth_time` is newer than its start, because `prompt=login` is only a
  request the browser can edit), and a reset code still sets a password. The
  OAuth consent page offers the provider too, and the return still has to be
  approved on a page carrying the handoff. The iPhone app (#286) can't carry
  that cookie out of its `ASWebAuthenticationSession`, so its trips are bound
  by the hash of an app-held secret instead and return to a fixed
  `yamp://sso/<handoff>` chosen by `client`, never a caller-supplied URL. Each
  rule has a test in `test_oidc.py`.
- **Tests run with SQLite foreign keys ON** (`enforce_sqlite_foreign_keys`).
  SQLite ships with them off, which silently turned every `ondelete` into
  decoration while production enforced them. Don't build a test engine without it.
- **Plans are pools, not calendars** (Q1/Q4). A `Plan` is a labelled set of
  `PlanMeal`s with an optional `slot` ("dinner"). No days, no dates. Don't
  introduce per-day scheduling.
- **The shopping list knows *why*.** `ListItem` identity is
  `(list, ingredient, unit)` and its quantity is the **sum of its
  `ListItemSource` rows**: one per contributing plan-meal/recipe, or one
  flagged `ad_hoc` per ad-hoc add. Adding a meal to a plan merges
  contributions; removing it deletes exactly its own rows from the active list
  and drops the line only when no source remains. Edits to a meal or recipe go
  through `resync_meal_contributions`, which is a **diff, never a rebuild**: a
  line keeps its id for as long as anything needs it, because that id is what
  a phone's queued tick is addressed to (Q11). What an archived list holds
  counts as bought, so an edit after the list is archived adds only the
  difference. A new list starts one of two ways: `/archive` (blank) or
  `/clear-basket`, which **moves** the unticked lines to the new list rather
  than copying them, so ids and sources survive and nothing unbought is
  archived as bought. It is an endpoint and not a flag on `/archive` because an
  older server would ignore the flag and archive the lot.
  An archived list is history, so its sources outlive their plan-meal
  (`plan_meal_id` is `SET NULL` and `meal_name` is kept): a NULL
  `plan_meal_id` no longer means ad hoc, and `ad_hoc` is what says so. Never
  mutate `ListItem.quantity` — it's a derived property.
- **Two requests at once are settled by the database, not by a read** (#324).
  A household has one active list because `uq_shopping_lists_one_active` says
  so; a check-then-insert goes through `database.insert_if_absent` (`ON
  CONFLICT DO NOTHING`, then read the row back), not a caught `IntegrityError`
  in a savepoint, which pysqlite commits early; a count or a flag moves by one
  conditional `UPDATE` (`freezer.take_portions`, `plans._set_cooked_at`,
  `shopping.archive_and_replace`), and only the request whose update changed a
  row does what follows from it. `tests/integration/test_races.py` holds
  requests at the worst moment, and runs against Postgres with
  `RACES_DATABASE_URL`.
- **Unit convention (Q2, amended by Q28), enforced in `services/units.py`.**
  Everything is stored metric (canonicalised to g/ml) or as a count of a
  singularised natural unit ("tin", "clove"). Spoons are accepted and stored as
  ml, with the spoon kept in `display_unit` for rendering only:
  `format_cooking_quantity` shows recipe and meal lines in spoons, the
  shopping list stays metric. Imperial and cup units are rejected for API
  clients with the exact conversion in the error; the backend's own JSON-LD
  ingestion converts instead (`INGEST_CONVERSIONS`). The list merges on an
  exact canonical unit after `services/densities.py` has put each share in the
  unit its food is bought in (salt in ml becomes g), and an amount-less share
  joins the food's line (`shopping._find_item`). A food missing from the
  density table keeps a line per dimension, by design. `units.py` is also the one list of unit words
  (`NATURAL_UNITS`, `CONTAINER_UNITS`, `UNIT_SYNONYMS`): the line parser
  (`services/ingredient_lines.py`) builds its regexes from them, so a new unit
  is one entry there, never a second list. The quick-add boxes parse on the
  client, so each has a copy: `MealsUnits.known` in the iPhone app's
  `Quantity.swift` and `UNIT_WORDS` in `web/js/units.js`.
  `test_ios_quick_add.py` and `test_web_client.py` fail until both have the
  new word too.
- **Parse once, reuse forever** (Q3). `source_url` is unique per household and
  is the cache key: re-posting a known URL returns the stored recipe with 200,
  never a duplicate, and never clobbers a recipe with `edited=True`. Ingestion
  is free schema.org JSON-LD extraction only; a page without usable JSON-LD
  returns 422 telling the calling AI to parse it and `POST /recipes` with
  `parse_source="ai"`. **The backend never calls an LLM.**
- **Ingestion is somebody else's page on the only event loop**
  (`services/recipe_parser.py`). The API runs one uvicorn worker, so anything
  a page can make slow stalls every household, `/healthz` included. Hence:
  the fetch has one deadline for the whole thing (httpx's timeout is per
  phase), asks for `identity` and inflates at most one layer of gzip or
  deflate itself, counting what zlib produces against the size cap (httpx
  inflates a chunk whole before anyone can count it); the routers commit
  before fetching so no pooled connection waits on a remote server, and run
  `extract_recipe` in a thread. Every regex over page text must stay linear,
  and whatever a page holds ends as a recipe or the 422:
  `parsed_recipe_to_payload` fits values to what a recipe can hold, because
  a validation error there is a 500 on an ingest that has already been
  charged.
- **Offline sync contract** (Q11). Clients may supply the `id` on ad-hoc adds;
  `ListItemSource.client_key` makes a replayed POST a no-op (returns 200, not
  201) on whichever of the household's lists the line is now, archived ones
  included, and item ids are honoured unless already taken. iOS
  `ShoppingListStore` renders *server truth + queued `PendingOp`s*, persists
  both to disk, and replays ops in order — changes there must preserve
  idempotency and id-remapping. Deleting an add the server hasn't answered for
  replaces it with a delete for the add's *own* id, never for a line it merged
  into, which is somebody else's (#350); a 404 to a delete is success. Only a
  refusal the API itself wrote drops an op (400/403/404/409/410/422 *with* a `{"detail": …}` body, see
  `APIError.refusal`), and the list shows its sentence; a 5xx, 408, 429, a
  proxy's page or an unreadable reply keeps the op and retries with backoff,
  and a 401 signs out and keeps it. The cache and queue are stamped with their
  owner (server origin, user, household) and follow `Session.onAccountChange`,
  which fires synchronously: another owner's queue is held back, never sent.
  A cancelled request is a `CancellationError` (shown nowhere, op kept), and
  `.unreachable` (DNS, TLS, refused, timed out) falls back to saved copies as
  `.offline` does. No store exists until the keychain has answered
  (`AppLaunch`): a phone not yet unlocked is not signed out.
  The token itself is bound to the server that issued it.
- **Aisle order** (`services/aisles.py`) is the default shopping-list sort
  order and its emoji vocabulary is published in the skill. Keep the two in
  sync. Households can override the *order* (never the vocabulary) per store
  via `/supermarkets` (`services/supermarkets.py`): the active supermarket's
  order drives the list sort and `GET /aisles`, which is how iOS learns it
  without an app change. Orders saved before a new aisle existed gain it at
  the end — adding an aisle must never invalidate a saved supermarket. A
  supermarket may also say where the *store* is (Q25) so a phone can match it
  on-device; the server never holds a user's position, and iOS sets a store's
  location only from place search.
- **The freezer is a tab of batches** (`services/freezer.py`, Q24). One
  `freezer_items` row per batch — a denormalised `label`, the portions *left*,
  `frozen_on` — with `meal_id`/`recipe_id` as `SET NULL` courtesies, so deleting
  a meal never empties a freezer. Every `POST /freezer` is a new batch, never a
  merge (two batches a month apart are two things to eat oldest-first); taking
  the last portion deletes the row, so the table is what is in the freezer and
  nothing else. A client changes a count with `/take` and `/add`, which are
  relative; a PATCH of `portions` is a recount and overwrites. It touches neither the plan nor the shopping list: eating from
  the freezer is not a cooking.
  A meal can still be *made of* freezer portions (Q30, `meal_freezer_items`):
  the line copies the batch's label, its link is `SET NULL` when the batch is
  eaten up, it never reaches the shopping list, and planning or cooking the
  meal takes nothing out: `POST /freezer/{id}/take` does.
- **Freezer labels are off unless two things are set** (`services/labels.py`,
  `routers/labels.py`). `LABEL_SERVICE_URL` is the operator's (a label service
  that owns a Bluetooth printer and draws a `freezer` template), so this server
  only ever dials an address its operator chose; the bearer token for it is the
  *household's* (`households.label_printer_token`, pasted in web Settings),
  because the printer in one kitchen is no other household's business. The
  token is never returned, logged or exported. `GET /freezer` publishes
  `can_print_labels` and clients show 🏷️ only then. Names are shortened here,
  not shrunk by the service, and the QR code is an uppercase `/L/<code>` short
  link (QR alphanumeric mode, so it fits the smallest code with the biggest
  modules) that redirects to the web app; free-text batches get none. Keep the
  homelab out of the repo: its URL lives only in the gitignored deploy config.
- **Recipe photo uploads are off unless the operator turns them on** (Q32,
  #280, `services/photos.py`, `routers/photos.py`). `RECIPE_PHOTO_UPLOADS_ENABLED`
  opens `PUT /recipes/{id}/photo`; off, it 404s and `GET /client-config` says
  `recipe_photo_uploads: false`, and clients show no picker. The JPEG lives in
  `recipe_photos`, never loaded with a recipe (no relationship: `Recipe.image_uploaded`
  is a correlated EXISTS), so backups carry it and deletes take it. The server
  strips every metadata segment but JFIF, ICC and Adobe and drops what follows
  EOI, without re-encoding, whatever the client did. It is served unauthenticated
  at `/photos/{token}.jpg` (256 bits; the link is the secret), so that path is
  logged as its template (`observability._SECRET_PATH_ROUTES`) and the token is
  not exported. The absolute URL is written into `image_url` once, from
  `base_url`, so every existing client shows it unchanged. One recipe, one
  picture: a replacement is a new token, a PATCH to another `image_url` (or null)
  deletes the upload, a reparse never replaces one, and a replacement never
  counts against `recipe_photos`. `RECIPE_PHOTO_MAX_BYTES` replaces the general
  body limit on that one route (`body_limit.py`). Off later means no new uploads
  only. The export carries each photo as base64, since a link back to the server
  you are leaving is not your data.
- **Cook mode's steps are derived, never stored as the method** (Q29,
  `services/cook_steps.py`). `instructions` stays one text field; `steps` is
  computed from it on every read, with each step's ingredients matched by name
  or by the word that says what the food is, never one that only says which
  ("bun" is the brioche bun, "burger" is not the burger sauce). A word
  another food shares matches nothing, unless the other is a product of it:
  "chicken" is the thigh, not the stock. An assistant may write better
  steps with `PUT /recipes/{id}/steps`, stored against a `fingerprint` of the
  method and the set of foods, and served only while that still matches:
  linking by `ingredient_id`, because lines are recreated on every edit.
  Writing steps does not mark a recipe `edited`. `spoken` is the server's, so
  every client reads a step the same way. `method` (Q34,
  `services/method_amounts.py`) is `instructions` cut into parts where a food's
  amount goes in brackets: drawn, never saved. A wrong amount is worse than
  none, so a food the method splits or already measures gets no bracket.
- **The household's assistant webhook is the one outbound call to an address
  a household typed in** (`services/assistant.py`). It gets ingestion's guard
  (https, public addresses, pinned dial) unless the operator lists the host in
  `ASSISTANT_WEBHOOK_PRIVATE_HOSTS`, needs a verified email, sends ids and
  this server's address but never the recipe, and is capped per household per
  hour because it spends the household's own AI usage. The token is the
  label printer's kind of secret: never returned, logged or exported.
  Auto-prepare is a debounced in-process task (`assistant.schedule`), lost on
  a restart by design: the button is still there.
- **Premium vs budget** (`services/values.py`, Q17). An ingredient's
  `value_tier` (`premium`/`budget`/`any`, plus a one-line `value_note`) is the
  household's own verdict — unlike an aisle it is **never guessed**, so no
  keyword table. It rides along on list items and recipe lines so it shows up
  at the shelf; the vocabulary is published in the skill.
- **Limits are config, and every one of them defaults to unlimited**
  (`app/limits.py`, `planning/08-freemium.md`). `LIMITS_PROFILE` is `unlimited`
  unless a deployment says otherwise, `households.tier` backfills to
  `unlimited`, and `enforce()` returns before it runs a single query when
  nothing is set — so a self-hosted instance sees no cap, no paywall, and no
  hint that a hosted tier exists. That is the whole feature, and three rules
  keep it that way. **Never bake a number into a default**: if one is tempting
  there, it has crossed the line into fencing off the tool. **Call `enforce`
  from the service layer, next to the insert** — a router holds no number and
  picks no status code; the module decides 402 (a tier cap a bigger tier would
  lift) or 403 (a fair-use ceiling, or a cap the top tier cannot lift), and one
  handler in `main.py` turns either into a response. And **never limit
  `/shopping-list*`**, in any tier: it is exempt from every billing block
  exactly as it is exempt from the client gate, because iOS drops any queued
  `PendingOp` the server refuses (Q11) — a cap there deletes what somebody
  typed in a supermarket. The one limit that is not a `COUNT` is URL ingests,
  which carries a monotonic per-month counter on the household because a count
  of rows would refund the quota every time a recipe was deleted. And a cap has
  to be one a household can get back under: **archived plans are not counted**,
  because there is no `DELETE /plans/{id}` (a plan's cooked history is why), so
  counting them would end the weekly loop at plan 21 with no way back.
  Whatever is configured is **published** by `GET /limits` (`routers/limits.py`
  over `limits.snapshot`) and, for the free tier alone, unauthenticated on
  `GET /client-config` — a signup page has nobody to log in as yet. The endpoint
  holds no numbers of its own, which is the point: a limit published from a
  second source is one that will eventually disagree with the one being
  enforced. It answers unlimited rather than 404 on an unconfigured server, and
  counts only what is actually limited, so the "no queries when nothing is set"
  promise holds there too.
- **Export is free in every tier, forever** (`services/export.py`,
  `GET /household/export`, `planning/08-freemium.md` §1). Nothing in
  `app/limits.py` touches it and nothing ever should — "take your data and go
  self-host" being one request is the whole answer to the hostage objection.
  The one thing that can say "wait" is `export.downloads` (one per household,
  three per process): a download holds a pooled connection while it's read.
  Two rules hold it together: **explicit field lists, never
  `__table__.columns`**, so the next billing column added to `households` can't
  silently join the file (a test fails when a new column is neither exported
  nor written down as excluded, so the omission is loud); and **rows are
  expunged one at a time while streaming** — `expunge_all()` invalidates the
  identity map the open result is still loading through, and everything after
  the first batch is lost.
- **Entitlement is one row, and lapsing is derived** (`services/entitlements.py`,
  `planning/08-freemium.md` §5). `households.tier` says which numbers apply;
  `paid_until`, `entitlement_source` and the price snapshot say until when,
  where it came from and what was agreed. **A null `paid_until` never lapses**,
  which is every self-hosted household, and it is what keeps the whole idea
  invisible on a server that sells nothing. `limits.effective_tier` is the only
  reader: past expiry plus `ENTITLEMENT_GRACE_DAYS` it answers `free` without
  anything rewriting `tier` — §5 promises nothing is deleted, so lapsing may
  change what a household can *grow* and nothing else, and keeping the stored
  tier is what makes a renewal one column rather than a reconstruction. The
  founding price is written once and `grant` refuses to overwrite it, because
  "founding price for life" stored on a row is only worth something if the code
  defends it. Comp/extend/revoke/list is `python -m app.entitlements` (an
  operator command on the box, like `app/provision.py`, never an endpoint), and
  `python -m app.dunning` from cron sends the two emails, each marked once so it
  never sends a third and never marked on a relay failure so it retries. That
  `revoke` is the operator's and immediate. A processor ending a subscription
  goes through `entitlements.expire` instead, which brings `paid_until` forward
  to the event and keeps the tier, so the grace period TERMS promises, the free
  caps after it and the lapse email all run as they do for any year that ran out.
- **Taking a payment is two switches, and both are off by default**
  (`services/billing.py`, `routers/billing.py`). `BILLING_PROCESSOR` +
  `BILLING_WEBHOOK_SECRET` let this server be *told* about payments;
  `BILLING_API_KEY` + `BILLING_PRICE_ID` (`billing_sells`) let it start one, and
  until both halves are set `POST /billing/checkout` does not exist either. The
  split is the point: a box can receive webhooks while holding no credential
  that could charge anybody. `POST /billing/checkout` is the household lead's
  alone, which is the one place Q23 gates on them, and it **grants nothing** —
  only a verified webhook with a billing period end does that, so an abandoned
  checkout leaves no trace. The household id rides in the checkout's custom data
  and has to land where the webhook reads it (`subscription_data[metadata]` for
  Stripe, `custom_data` for Paddle, `checkout_data.custom` for Lemon Squeezy);
  a payment that names no household is an orphan and somebody has paid for
  nothing. **`managed_payments[enabled]=true` is what makes Stripe the merchant
  of record** — omit it and the payment still succeeds, with the EU VAT silently
  back on us, which is the whole reason §7 chose an MoR. Pin
  `Stripe-Version`: that parameter exists only from `2025-03-31.basil`, and the
  account default is a dashboard setting this server cannot read.
  `GET /client-config` publishes `billing_enabled`, the single answer to "does
  this server sell anything", which is a different question from whether it
  limits anything. Checkout and portal share one per-household allowance per
  hour (`BILLING_RATE_LIMIT_PER_HOUR`, `deps.charge_billing_call`, 429 with a
  sentence), charged after every other refusal, because each is a request to the
  processor on the operator's key.
- **What the webhook *keeps* is as load-bearing as what it grants** (#128, #129,
  both found by putting a real sandbox payment through the deployment). The event
  carries the list price and the processor's customer id, and dropping either cost
  a real promise. §2's founding price is defended by `entitlements.grant` and was
  defending an empty column, so take the price **from the event** before
  `BILLING_PRICE_PENCE` (the setting is what this server *offers*; the
  snapshot is what this household *agreed*, and they diverge the day the price
  changes; the setting is only the fallback for an event that names no price),
  take the **list** price rather than the invoice total (or the VAT a
  merchant of record adds for one country makes two founding prices differ), and
  on a renewal let a differing price **keep** the snapshot rather than refuse the
  grant — refusing is somebody paying and not being credited, for the sake of a
  column. Managing or cancelling belongs to the processor, because they are the
  seller, but **link a portal *session*, never a login page**: the no-code link
  asks somebody who is already signed in for their email and then emails them a
  link, so `POST /billing/portal` mints one against the stored customer id and
  `BILLING_MANAGE_URL` is only the fallback for comps, older rows, and the two
  processors that hand out per-subscription URLs instead. It also keeps **which
  subscription** the entitlement follows and whether it renews
  (`billing_subscription_id` and `_state`), the processor's time for the newest
  event applied (`billing_event_at`), and **whose card it is** (`billing_user_id`,
  from the `user_id` the checkout puts beside the household id). Billing belongs
  to that payer rather than to whoever leads today: the portal is minted for them
  alone.
- **The billing webhook is off unless configured, and its failures are loud**
  (`services/billing.py`, `POST /billing/webhook`). Unset `BILLING_PROCESSOR`
  and the route **404s** rather than existing and refusing — a self-hosted
  instance must not be able to acquire billing by accident, the same posture
  `/metrics` takes without a token. The signature *is* the authentication
  (the caller has never heard of this app's accounts), verified constant-time
  against the raw body. **Stripe Managed Payments, Paddle and Lemon
  Squeezy are all supported and the choice is a setting.** The requirement is a
  merchant of record — somebody else being the legal seller, so EU B2C VAT is
  theirs to file — and that is *not* the same as "not Stripe": Managed Payments
  is Stripe acting as MoR (ordinary Stripe is not). Stripe's is the scheme a
  hand-rolled verifier gets wrong: **several `v1` signatures can be live at once**
  while an endpoint secret rolls, so any match counts, and every other scheme
  must be ignored because `v0` is a deliberately fake test signature.
  **No webhook may ever grant without a billing period end** — a grant with no
  expiry never lapses, so it would hand out a subscription nobody has to renew. `billing_events` is the idempotency
  ledger and the reason a retry cannot grant a second year — processors retry
  on any non-2xx, so the blip between granting and answering 200 is the
  expected case, not a rare one. **Deterministic failures answer 200 on
  purpose** (a duplicate, an unknown household, an entitlement refusal):
  retrying would fail identically, so they are counted and alerted on instead,
  which is the whole point — `increase(meals_billing_webhooks_total{outcome=~
  "orphan|refused|bad_signature|unsigned|stale|unreadable"}[1h]) > 0`. Only
  genuinely transient failures are left to 500 and be retried. **A grant needs
  the money to have arrived**: a subscription snapshot is read by its status
  (`_STATUS_ACTIONS`), because Stripe moves `current_period_end` on *before* it
  charges a renewal. `active` and `trialing` grant; `past_due`, `unpaid`,
  `incomplete` and `paused` hold the expiry to the event (outcome `unpaid`, then
  grace), and so does a Stripe `active` with `pause_collection` set, which rolls
  its period on with nothing paid; an unknown status is refused. **A grant is
  for what this server sells** (Q31, #260): the first item's price (Lemon
  Squeezy's `variant_id`) must be `BILLING_PRICE_ID` or one of
  `BILLING_ACCEPTED_PRICE_IDS`, or it is refused; only grants are checked, and a
  box naming no price checks nothing. **When the price on sale changes, the old
  id goes into `BILLING_ACCEPTED_PRICE_IDS` in the same deploy**, or every
  renewal on it is refused. **Only the subscription it follows, in
  order, moves an entitlement**: an event about another subscription, an older
  one, or one for a subscription that has ended is ignored; a second
  subscription paying for a household already paid for is refused, because
  somebody is paying twice; and no processor event changes a comp in force. An
  ending for a household that is not here is ignored rather than orphaned, since
  only a payment can be an orphan, and Lemon Squeezy's unsigned `X-Event-Name`
  may only agree with the signed `meta.event_name`. **The order is settled by
  the database, not by a read** (#260): the household is loaded `FOR UPDATE`
  (Postgres), and the newest-event time is moved by one conditional `UPDATE …
  WHERE billing_event_at IS NULL OR billing_event_at <= :at` before anything is
  applied (`_claim_event_time`, the `_claim_invite` shape), because SQLite takes
  no lock on a read. It is staged with the change it guards, so a refused grant
  rolls it back.
  And **an event makes one commit** (#331): `grant` and `expire` are called
  with `commit=False`, so the change and its ledger row land together. The
  operator's CLI uses their default, which commits.
- **A demo server deletes every household on it** (`services/demo.py`,
  `routers/demo.py`, `python -m app.demo`). `DEMO_MODE` is off everywhere but
  the public demo (`demo-meals.marcuslab.uk`): there, "Try the demo" in the web
  app registers an ordinary account (every signup guard applies), `POST
  /demo/fill` fills its empty household from `DEMO_DATA_FILE` *through the
  public API* over an in-process transport, and an hourly reap (a task in
  `main.lifespan`, demo servers only; `python -m app.demo` by hand) deletes every
  household older than `DEMO_HOUSEHOLD_TTL_HOURS`, whoever made it. `reap`
  raises unless `DEMO_MODE` is on, and that guard must stay: on any other
  server it is a mass deletion. The data file holds a real library, so it lives
  with the gitignored deploy config, never in this repo.
- **Instance ceilings are the other axis** (`MAX_HOUSEHOLDS`, `MAX_USERS`, at the
  bottom of `app/limits.py`). They bound how many households the *box* holds
  rather than what one costs, so no tier reaches them and none of the above
  applies: they answer **503**, because the caller has done nothing wrong and
  "full" means "later, yes" in a way 403 cannot. Only `POST /auth/register`
  can cross one — `/auth/invites/redeem` moves an existing user and can only
  lower the household count — and the sentence depends on who is knocking: a
  stranger gets the waitlist, somebody holding an invite is told their code is
  still good, because a household here is already expecting them. Keep the
  check after the duplicate-email 409 and before anything is written, so a
  refusal leaves no half-made household and no spent invite. Both ceilings are
  published as `/metrics` gauges beside the counts they bound (`+Inf` when
  unset, never 0 — a dashboard divides one by the other).

### The web client (`web/`)

Ships inside the backend image (repo-root build context, like `skill/`) and is
mounted at `/app` with the same two-place directory lookup; browsers hitting
`/` with no `marketing_url` configured are redirected there. Rules that keep
it boring to operate:

- **No build step, no external requests.** Hand-written CSS + ES modules the
  browser loads directly; recipe `image_url`s are the one external fetch
  (allowed by the CSP in `index.html`). Don't introduce npm, bundlers, or CDN
  scripts.
- **Assets are served `Cache-Control: no-cache`** (`_RevalidatedStaticFiles`)
  because there are no hashed filenames — every load revalidates by ETag, so a
  deploy shows up on the next page load. Don't "optimise" this into long-lived
  caching without adding content hashes.
- It identifies as `X-Meals-Client: web/1.0 (1)`; only `ios/*` is ever gated,
  and the web app deploys *with* the server, so it can never be older than the
  API — no gate, no version ceremony.
- The XSS boundary is the `html` tagged template in `js/dom.js` (everything
  interpolated is escaped unless it is itself a template). Never build DOM
  strings outside it.
- Dialog code must not depend on the `close` *event* — some embedded browsers
  never deliver it; `openDialog` patches `close()` to also remove the element
  and to run `onClose`, which is where a promise waiting on a dialog settles.
- **Failure and lateness are handled in `js/dom.js`, once.** A page renderer is
  wrapped in `page()`, which gives every load an element of its own (so a late
  answer can't draw over the page you moved to; `root.isConnected` asks whether
  you are still there) and shows a retry when a load fails. A button or form
  that calls the API goes through `action()` or `onSubmit()`, which hold it
  down and show the error. A search box over a list is a `searchPicker()`.
- `js/units.js` is the list of unit words the quick-add box knows, a copy of
  `services/units.py` that `test_web_client.py` keeps in step.
- **"New plan" wraps up the plan it replaces, first.** The API allows more
  than one active plan and every one of them feeds the shopping list, so a new
  plan that left the old one open would count each carried-over meal twice.
  The plan page lists any other active plan for the same reason.
- **No inline `style` attributes**: the CSP's `style-src 'self'` forbids them.
  A computed width (the allowance bars in Settings) travels on a data attribute
  and is applied through the CSSOM, which CSP deliberately does not police.
- **It is the only client that shows a household its allowances**, and it shows
  them only where there is something to show: Settings reads `GET /limits` and
  the signup screen reads the unauthenticated `GET /client-config`, and on a
  deployment that has configured nothing both are silent. `limited` is the
  switch rather than the numbers, so a household comped to the unlimited tier on
  a server that *does* limit things is still told where it stands. Neither
  surface names a price or points anywhere to pay one — whether this server
  sells anything at all is a question neither endpoint answers. `settings.js`
  carries a label for every resource in `app/limits.py` and the signup note a
  phrase for every household-wide one, both linted by
  `tests/unit/test_web_client.py`, because this is the second place that
  vocabulary is written down. Downloading the household export is here too, on
  the same footing as everywhere else: free of every limit, in every tier.
- The 4xx `detail` strings the API writes for AI clients are shown verbatim in
  toasts — another reason to keep them human sentences.

### Client/API compatibility

The skill and the MCP server ship with the API, so **iOS is the only client
that can be older than the server**, and once a build is on TestFlight it can't
be recalled. The contract is therefore **additive-only**:

- Never remove or rename a response field — deprecate by leaving it populated.
  Swift `Codable` ignores unknown keys, so *adding* fields is always safe.
- Never add a required request field, and never tighten validation on an
  existing one.
- New behaviour goes behind a new endpoint or a new optional query param.
- Never change the meaning of an existing value in place (re-canonicalising a
  unit, renumbering an enum) — that's the one class of change a tolerant
  decoder can't absorb.
- Keep the iOS models free of `String`-backed enums for server vocabularies
  (aisles, slots). A new aisle must never be a decode error.

**The iPhone app carries no commerce, and that is a rule about sentences rather
than about screens** (`planning/08-freemium.md` §6, issue #100). The listing
rests on guideline 3.1.3(f), which exempts a free companion to a paid web tool
only while there is "no purchasing inside the app, *or calls to action for
purchase outside of the app*" — and Apple counts metadata as part of the app,
so `ios/AppStore/metadata.md` is in scope too (a unit test lints the fenced
blocks that actually ship). Three things follow. A billing refusal must stay an
**ordinary inline error**: 402, 403 and 503 fall through `APIClient` to
`.server(status:detail:)` and are shown verbatim, which is why every build
already in the wild handles one correctly and why nothing may special-case them.
**Only a 426 may blank the app** behind `UpgradeRequiredView`; a cap that did
would read as broken functionality and invite the 2.1 rejection this app has
already had once. And the server's refusal sentences have to be true on a
self-hosted box, which is the tell that they point nowhere — `tests/unit/
test_limits.py` asserts that for every one of them. The US storefront now
permits calls to action (verified 2026-08-22, §6); one binary ships worldwide,
so the strictest storefront still sets the rule.

`app/client_gate.py` is the escape hatch for the rare change that can't be
additive. The app sends `X-Meals-Client: ios/<version> (<build>)`; builds below
`min_ios_build` get a 426 and a blocking upgrade screen. Two rules:

- **Requests without that header are never gated** — curl, assistants and the
  MCP server must keep working.
- **The offline queue always drains.** `/shopping-list*` is exempt (and must
  stay exempt), because a blocked app that can't flush its queued `PendingOp`s
  destroys the user's data rather than merely showing them a stale UI (Q11).

Raising `MIN_IOS_BUILD` is a deploy-time decision that cuts off every install
below it, so it stays at `0` until a change genuinely forces it; the config
refuses a floor above `current_ios_build`. `GET /client-config` publishes both
numbers and the app checks it at launch and on every foreground.

**Bumping `CFBundleVersion` in `ios/Meals/project.yml` is four steps, not one**
— the full ritual is at the top of [ios/CHANGELOG.md](ios/CHANGELOG.md), which
is also the record of which builds actually reached TestFlight or the App Store.
In short: bump above the highest build *in App Store Connect* (uploads have come
from outside this repo), add a ledger row, upload, then move
`current_ios_build` to match, or nobody is ever told a newer build exists.
`CFBundleShortVersionString` must be **higher than the released App Store
version**, not equal to it: 1.0 is `READY_FOR_SALE`, so its pre-release train
is closed and an upload carrying 1.0 is a 409. Build 24 opened the `1.1` train,
which the upload itself created — no version record needed until something is
actually submitted for review. (Builds 1–15 went up as `0.1` and can never
attach to any of it.)

### AI-facing surfaces

Error strings, endpoint docstrings and MCP tool descriptions end up in an
agent's context — they are part of the product. Every 4xx should say what to
do instead (see the 409 in `routers/shopping.py` for the shape).

The MCP server (`mcp/meals_mcp/server.py`) runs in two modes: **stdio** with
`MEALS_API_TOKEN` from the env, and **http** (deployed at `/mcp`) which holds
no credentials and forwards each request's `Authorization` header to the API
verbatim — never add a server-side token fallback in http mode. With OAuth on
(`MEALS_MCP_OAUTH`, or the API's own `OAUTH_ENABLED` when mounted) the http app
is wrapped in `RequireCallerToken`, which answers a request without a token the
API accepts (`GET /auth/me`, still with the caller's own header) with the 401 +
`WWW-Authenticate: Bearer resource_metadata=...` that starts a client's
sign-in. Build the app through `http_app()` so both deployments get it. That header
reaches the tools through the `_capture_caller_headers` middleware, which
publishes them in a contextvar for the life of the request: SDK 2.0 only hands
the request context to a handler that declares a `Context` parameter, and the
alternative is threading one through all 37 tools and their helpers. Keep the
middleware registered — without it every remote call silently drops to the
stdio env-token path.

http mode is served in **two places from one codebase**: its own container
(what the swarm routes `/mcp` to) and, since it is a path dependency of the
backend, the API process itself via `app/mcp_mount.py`. That second one is
what lets a single container be the whole product on hosts that only give you
one, so the constraints it adds are load-bearing:

- It is a Starlette `Route`, not `app.mount()`: mounting redirects `/mcp` to
  `/mcp/`, and a 307 on a POST is not something every MCP client follows.
- The session manager is entered once, in the API's lifespan, and the SDK
  refuses a second `run()`. Tests skip lifespan, so a test that reaches `/mcp`
  enters `mcp_mount.running()` itself and gets exactly one pass.
- The mounted server still calls the API **over HTTP** (loopback,
  `MCP_API_URL`), like any other client. It must never reach for the database
  or a service function; that boundary is the reason one wrapper serves both
  deployments.

`skill/` is shipped inside the backend image (hence `docker build` uses the
**repo root** as context, not `backend/` — the same reason `web/` and now
`mcp/` are in it) and served unauthenticated with
`{{API_URL}}` substituted from the request's forwarded-proto/host headers.
Keep `SKILL.md`, `prompt-pack.md` and the API in step when endpoints change.

`PRIVACY.md`, `SUPPORT.md`, `TERMS.md` and `CREDITS.md` ship the same way and
render at `/privacy`, `/support`, `/terms` and `/credits` (`routers/pages.py`). **The first two are the
App Store's privacy and support URLs**, so a build that fails to COPY them takes
down a live store listing — which is why CI curls all three against the built
image. They're also exempt from the client gate: someone stuck on the upgrade
screen is exactly who needs them, and deciding whether to keep paying must not
require updating an app first. Every deployment serves all three, including the
ones that sell nothing, so `TERMS.md` opens by saying that almost none of it
applies to a self-hosted instance — keep it true on a server with no commerce,
the same test the limit refusals have to pass. Cross-page links are written as
prose plus a code span (`/privacy`) rather than as markdown links: a
root-relative link 404s for anyone reading the file on GitHub, and a repo-
relative one 404s on the served page.

`CREDITS.md` is the odd one out: no licence in the image requires it (every
wheel installs its own licence file, which is what MIT, BSD and Apache-2.0
actually ask of a distribution), so it exists because a project that asks to be
self-hosted should be able to say what it stands on. That makes rot the only
real risk, so it is linted rather than trusted: `tests/unit/test_credits.py`
resolves both `uv.lock` files to what `uv sync --no-dev` installs **on Linux**
and fails on a shipped-but-uncredited package, a credited-but-gone one, or a row
with no licence. Direct dependencies live in the first table with a line saying
what they do here, and that split is linted too, against the two `pyproject.toml`
files. Everything that is not a Python package (Postgres, rclone, SwiftUI) is
hand-written in bullets, which the lint ignores by only reading table rows.

The web app's Settings has an **About card**, and it is the only route from
`web/` to any of those four pages; `tests/unit/test_web_client.py` lints it
against the pages router, so a new page fails until it is linked. iOS links
`/credits` and, deliberately, **never `/terms`** — that is the page with the
price on it, and the listing rests on 3.1.3(f). Because there is no iOS job in
CI, that absence is asserted from `tests/unit/test_app_store_metadata.py`
alongside the metadata lint.

**No text holding a NUL gets past the edge** (#332): `deps.refuse_nul` is a
dependency of the whole app, because a Postgres text column can't store one and
a 500 in the offline queue is retried for ever. A schema doesn't have to think
about it; a route that parses its own body does.

## Testing

`backend/tests/conftest.py` pins `DATABASE_URL` to in-memory SQLite and
disables rate limiting **before importing any app module** — keep new imports
below that block. Tests drive the ASGI app through `httpx.AsyncClient`
(`auth_client` is pre-registered); use the shared builders in conftest
(`create_recipe`, `create_meal`, `create_plan`, `get_list`) rather than
hand-rolled payloads. `asyncio_mode = "auto"`, so no `@pytest.mark.asyncio`.
External HTTP is stubbed with `respx` — tests never hit the network.

Model changes need an Alembic revision (`make migration m="..."`); tests
create tables from metadata and won't catch a missing migration.
`tests/unit/test_migrations.py` is the exception: it runs `alembic upgrade
head` on a SQLite file (what a one-container install boots on) and compares
every foreign key it leaves, ON DELETE included, with the models'. That is the
check `alembic check` can't make, because SQLAlchemy's SQLite reflection folds
two keys on one column into one. A migration that changes a key on SQLite has
to drop the old one by name, and a reflected rebuild has no name for a key
declared without one, so it copies the old key along with the new. Either
rebuild from an explicit definition (`copy_from`, as 67a229a2837f does) or give
the reflected keys names to drop them by (`naming_convention`, as b9b700d074ec
does).

`.github/workflows/ci.yml` runs `make lint` and `make test` on every push and
PR, plus the two things the local suite can't see: `alembic upgrade head` +
`alembic check` against real Postgres (the missing-migration and
Postgres-vs-SQLite gap above), and a `docker compose` smoke that boots both
images and repeats the deploy's checks — `/healthz`, `/client-config`,
`/skill` (asserting `{{API_URL}}` was substituted and the skill shipped in the
image), `/prompt-pack`, an MCP initialize handshake, then `app.seed` end to
end. There is no iOS job: macOS runners are billed per minute, so
`make ios-build` / `make ios-test` stay local.

## Deployment

Docker Swarm behind Traefik on `meals.marcuslab.uk` (api + mcp + Postgres).

**`deploy/` is gitignored and local-only** — it describes one specific set of
machines, so it's deliberately not in the public repo. It's on this machine and
backed up under `~/meals-local-deploy/`. Don't re-add it to git; if the deploy
needs changing, change it in place. `docker-compose.yml` is the public reference
deployment and the one CI boots. It is also what `make up` runs on strangers'
servers, so its Postgres is published on `127.0.0.1` only (Docker's published
ports bypass ufw) and its password is `POSTGRES_PASSWORD`, whose default of
`meals` is for laptops. Don't publish that port on all interfaces again.

Because it is untracked, `deploy/` is absent from every git worktree. `make
deploy` falls back to the main worktree's script and hands it the current tree
via `MEALS_REPO_ROOT`, which matters only in build mode below. Keep those two
in step if either moves.

**`deploy/deploy.sh` has two modes, and the default is the registry one:**

- **registry (default).** Pulls `ghcr.io/marco308/meals{,-mcp,-backup}:$MEALS_VERSION`
  (default `latest`) on zaphod, reads back each image's digest, and deploys
  *those digests*. Nothing is built, and the only thing synced is the stack
  file. The digest is what fixes the oldest wart here: it is part of the
  service spec, so `docker stack deploy` sees a real change and rolls it out
  by itself — no `service update --force`, and a deploy that changes nothing
  correctly does nothing. The script then asserts each service is running the
  digest it asked for, so "reported success and rolled nothing" is now a
  failure rather than a thing to notice later. It can only ship released code.
  **Verification waits for the rollout to converge** (`UpdateStatus.State`) and
  then checks the live `api_version` against the release it deployed: with
  start-first the outgoing container keeps serving, so checking early tests the
  image being replaced. The first digest deploy did exactly that and printed
  the old version while calling itself a pass.
- **build** (`MEALS_DEPLOY_BUILD=1`). The old path: rsync this tree to the
  node, build all three images there, force the services. Keep it. It is the
  only way to ship a branch that has no tag, which is exactly what you want
  when a fix is being proven before it is released.

Both then verify `/healthz`, `/client-config`, `/skill`, `/prompt-pack`, the
privacy and support pages, the web app and an MCP initialize handshake through
Traefik. In that script, keep every check a bare command — `curl … && echo` is
exempt from `set -e`.

The three images the stack runs are published by the release workflow, so
**a new service in the stack needs a new image in that matrix**, not a
`docker build` on the node.

**Rollouts are zero-downtime and it takes two settings, not one** (both in the
gitignored stack file, which is why they're restated here). api and mcp run one
replica each, and `make deploy` used to drop every request for a few seconds.
It needed:

1. `order: start-first` on api and mcp. Swarm's stop-first default killed the
   only task before starting its replacement.
2. `traefik.docker.lbswarm=true` on both. With start-first alone the deploy
   still failed requests for ~9.5s, because Traefik was picking task IPs
   itself: swarm reports a container Running the moment it starts, but api
   waits for Postgres and runs `alembic upgrade head` before uvicorn binds, so
   Traefik sent traffic to a port nothing was listening on (502) and to the
   retired task's overlay address after it vanished (hangs until timeout).
   Routing to the swarm VIP instead means ingress only reaches tasks that pass
   their healthcheck. Traefik here is v2; v3 renames the label to
   `traefik.swarm.lbswarm`.

Verified by polling `/healthz` every 200ms through Traefik across a full
`make deploy`: 468/468 requests 200, worst response 366ms.

Two things follow from the fix and they constrain what you may deploy:

- The container healthcheck is now the cutover gate *and* what admits a task
  to the VIP, so its interval bounds the rollout. It's 5s with a generous
  `start_period`, not the 30s Docker suggests. Don't raise it back.
- Old and new tasks overlap for a few seconds, and the new one runs
  `alembic upgrade head` **while the old code is still serving**. Additive
  migrations are safe; one that drops or renames something the old code still
  reads will break the outgoing task for that window, so split it
  expand/contract across two deploys. This is the same additive-only
  discipline the iOS client contract already demands, now applying to the
  schema during a rollout.

Postgres stays stop-first on purpose — one replica on one local volume can't
have two tasks at once. That is also why **the stack file pins `db` by
digest** (`postgres:17-alpine@sha256:…`): a floating tag re-resolves on every
`docker stack deploy`, so the first deploy after upstream republished it
restarted Postgres in the middle of the api's rollout, and the new task failed
its migration and rolled back (twice, the second time stopping autodeploy).
Bump the pin on its own, never with a release: the recipe is in the comment
above that line, and it ends with redeploying the release already live so
only `meals_db` rolls.

### Releases

`git push origin v1.2.3` is the ritual, and the **version in the code has to
match the tag first** (`backend/pyproject.toml`, `mcp/pyproject.toml` and the
FastAPI `version=` in `backend/app/main.py`). A release job checks all three
and fails the release if any disagrees, because v1.0.1 shipped an API that
reported 1.0.0 and the deploy compares the live `api_version` against the
release it deployed. After that, `.github/workflows/release.yml`
builds all three images for amd64 and arm64, pushes them to GHCR
(`ghcr.io/marco308/meals` = the product, `…/meals-mcp` = the MCP server alone,
`…/meals-backup` = the pg_dump sidecar the swarm runs), runs the published API
image with **no arguments and no database service** to prove the one-container
story still holds, then cuts the GitHub release. A
failure in that verify job means the tag is public but the release is not, so
fix forward with a new tag rather than deleting one people may have pulled.

Both packages came out **public** and anonymously pullable, inherited from the
repo (checked against the GHCR API on the 1.0.0 tag, `linux/amd64` and
`linux/arm64`, tags `1.0.0`, `1.0` and `latest`). That is worth re-checking if
a release ever publishes under a different account or a private repo, because
package visibility is a package setting with no REST endpoint behind it: the
fix would be a manual flip in the package's settings. The release's verify job
logs in to GHCR so it passes either way.

Two properties of the image are part of the contract now, because a host may
depend on either and neither is visible from the API:

- **It runs as uid 1000** and writes to exactly one path, `/data`. A bind mount
  has to be `chown 1000:1000` first (named volumes inherit the ownership from
  the image). Don't add a step that writes anywhere else at runtime.
- **It defaults to SQLite under `/data`**, so `docker run` with nothing set
  works. `DATABASE_URL` overrides it, which is what every Postgres deployment
  here does. Migrations run on boot on both engines, so a migration that is
  Postgres-only breaks the default install rather than just CI. The SQLite
  database runs in WAL mode (`database.configure_sqlite_locking`), so `/data`
  holds `meals.db-wal` and `meals.db-shm` beside it, and a copy of `meals.db`
  alone can miss the latest writes.

### Backups

`backup/` is a sidecar in the same stack: nightly `pg_dump -Fc`, each dump read
back with `pg_restore --list` before it counts, 7 daily + 4 weekly, and a gpg
AES-256 copy pushed off the node with rclone (Google Drive here). Its one event
line per run is `logger=meals.backup` in the same JSON shape as
`app/observability.py` — that is what the freshness alert watches, so don't
change its `outcome=ok|error` fields without moving the alert with it.

Two rules constrain anything built on top:

- **Restore whole, never piecemeal.** `household_id` columns carry no
  `ondelete` and the deletion order lives in `services/accounts.py` (Q20), so
  cherry-picking tables out of a dump can leave rows the app would never have
  produced. `restore.sh` restores into a scratch database for exactly this
  reason; copy out of that if you need surgery.
- **The image tracks the db image's major version.** `pg_dump` refuses to dump
  a server of a newer major than itself, so `backup/Dockerfile`'s
  `FROM postgres:17-alpine` and the `db` service's tag move together. Within a
  major nothing needs to match, which is why the Dockerfile keeps the floating
  tag (and its security patches, on every release) while prod's `db` is pinned
  by digest.

Open items and deferred work live in `BACKLOG.md`.
