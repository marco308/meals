# 04 — Decisions Log

All questions answered. This is the decision record; every decision below is implemented — see [05-status.md](05-status.md) for traceability (Q12/Q15 public exposure: mechanism built, homelab deploy pending).

## Product shape

**Q1 — Shopping lists: one live list** for now. Archive on completion; multiple named lists is a maybe-later.

**Q2 — Quantities & merging: the writing client normalises (option c), against a strict convention.**
Every quantity submitted to the API must be either:
- **metric** (g, kg, ml, l), or
- **a count of a natural unit** ("2 tins", "3 cloves", "1 bunch", "6 items")

No cups, oz, sticks of butter, etc. — the AI (or human) converts before writing. The backend then only merges exact-matching units, which stays simple and predictable. The published skill/prompt pack (Layer 3) carries the conversion rules.

*Amended (#187):* a stick is a natural unit when it is celery or cinnamon, and 113 g when it is butter, so the API refuses `stick` only for butter and the ingest parser converts butter sticks to grams. Every unit the API refuses has to have an ingest conversion (quart and gallon had none, and were stored as the food "quart stock"); a test holds the two lists together.

> ⚠️ **AMENDED by Q28 (2026-10-25):** tsp and tbsp are accepted and stored as ml with the spoon remembered for display, and weight and volume shares merge where the ingredient has a density. Metric storage and "no imperial" stand.

**Q3 — Manual (no-URL) recipes: yes, in v1.** Title + ingredients minimum; steps optional.

**Q4 — Plans are weekly-ish entities.** A plan has a loose label/date-range ("w/c 20 July"), can be archived, and a new plan can be started by copying a previous one ("same as two weeks ago"). Still no per-day/per-meal scheduling inside a plan — just grouped options.

**Q5 — Staples flag: yes.** Ingredients flagged as staples are excluded from the shopping list by default, with a toggle to reveal them for a **"staples check"** before shopping.

**Q6 — Supermarkets (for later F5): Sainsbury's, Ocado, M&S.**

**Q7 — Separate identities from day one.** Real per-user accounts and auth are **in v1** (not the static-API-key shortcut). Working assumption: multiple user accounts sharing one household's data (one recipe library, one plan, one list).
> ✅ **RESOLVED (Q16, 2026-07-24):** Implemented as assumed — all v1 users share one household (one library, plan, list). The household is modelled explicitly (own table, FKs everywhere) so multi-household tenancy stays a cheap future change.
> ⚠️ **AMENDED by Q19 (2026-07-25):** how you *join* a household changed. Users still share one household's data; registration no longer puts you in someone else's.

**Q8 — MVP cut: approved**, amended by Q7 (auth/user accounts promoted into v1).

## Infrastructure & access

**Q9 — Stack: Python / FastAPI**, following the podcast-manager pattern (FastAPI, async SQLAlchemy, Alembic migrations, Docker image per service).

**Q10 — Database: Postgres** in its own Docker container (departure from podcast-manager's SQLite — justified by multi-user auth and concurrent AI + app writes).

**Q11 — Frontend: native Swift/SwiftUI iOS app.** **Offline support for the shopping list is a hard requirement** — check-off must work in a supermarket with no signal and sync when back online.

**Q12 — Public internet exposure: yes**, via the existing homelab ingress (Docker Swarm + Traefik + Let's Encrypt on a `*.marcuslab.uk` subdomain), same pattern as podcast-manager.

**Q13 — Recipe parsing: hybrid.** Backend extracts `schema.org/Recipe` JSON-LD itself (no LLM, covers most sites); pages without usable JSON-LD are parsed by the user's AI, which submits the structured recipe via the API.

## AI layer

**Q14 — Target AI: any LLM.** No single-assistant favouritism. Priorities: (1) clean OpenAPI-documented REST API usable by anything, (2) MCP server for the growing set of MCP-capable assistants, (3) a portable "prompt pack" version of the skill so non-MCP/non-Claude AIs get the same playbook.

**Q15 — Remote MCP in v1: yes.** MCP served over HTTP(S) at the public endpoint with per-user auth tokens, so cloud-hosted AIs can connect. (Local/stdio use still works against the same server.)

## Newly raised

- **Q16** (above, under Q7): ✅ resolved — implemented as assumed, then amended by Q19.

**Q17 — Premium vs budget, per ingredient: yes** (2026-07-25, inspired by the
blind premium-vs-budget tastings). Ingredients carry a `value_tier` —
`premium` (⭐ worth paying up for), `budget` (💷 own-brand is fine) or `any`
(no opinion, the default) — plus a one-line `value_note` reason. Decisions:

- It hangs off the **ingredient**, not the recipe or the list line, so the
  verdict is decided once and applies everywhere that ingredient appears.
- It is **never guessed** — unlike an aisle, "is the posh one worth it" is a
  household's own taste and budget. No keyword table; the user or their AI
  sets it, and the skill tells AIs to suggest but not assume.
- The tier and note ride along on shopping-list items and recipe lines, so the
  advice appears at the shelf rather than in a settings screen.
- No price tracking, no supermarket-specific products: that's still F5.

**Q18 — Servings scaling, per meal-recipe link: yes** (2026-07-25, issue #32 —
batch cooking for the freezer). A recipe can sit in a meal at a multiple of its
own quantities. Decisions:

- The factor lives on the **meal↔recipe link** (`meal_recipes.scale`), not on
  the recipe (it would leak into every other meal) and not on the meal (a meal
  can be "×2 the curry, ×1 the rice").
- It is a **factor, not a target servings count**. `Recipe.servings` is
  nullable, so an ingested recipe without it could not derive one; a servings
  target is a client-side convenience where servings is known.
- Loose ingredients are **not** scaled — they're already stated as the absolute
  amount the meal needs.
- **Stored exact, rounded up only for display on the shopping list**: a half
  tin is not buyable, so the list shows "1 tin", but the stored quantity stays
  the exact sum of its sources — otherwise two meals each needing half a tin
  would buy two. Recipe lines are never rounded: that's what you cook.
- The API stays additive: `recipe_ids` keeps working and means ×1; the new
  `recipes: [{recipe_id, scale}]` carries the factor. Sending both is a 422
  rather than a silent winner.
- The scale is captured on the `cooked_event`, because "what we actually
  cooked" includes how much of it.

**Q19 — Registration creates a new household; joining one needs an invite: yes**
(2026-07-25, prompted by opening the repo to the public). This **amends Q7/Q16**,
which had registration join the single existing household. That was defensible
while the code was private and the deployment was one family's; published
alongside a live URL, it meant any stranger who signed up landed inside that
family's recipes, plan and shopping list, with write access. Decisions:

- **`POST /auth/register` with no invite code creates a new, empty household**,
  optionally named via `household_name` (default "Home"). The reversed default is
  the whole point: the failure mode of getting this wrong is a data breach, so
  the safe outcome has to be the one you get by doing nothing.
- **Joining an existing household needs a single-use invite code** from
  `POST /auth/invites`, issued by a member of it. Codes are 12 Crockford-base32
  characters (~60 bits) shown as `XXXX-XXXX-XXXX` — short enough to read off one
  phone and type into another, long enough that guessing is hopeless behind the
  existing `/auth/register` rate limit. Stored as a SHA-256 hash like every other
  credential, shown once, and forgiving about case, separators and look-alike
  characters on entry.
- **Invites are honoured even when `REGISTRATION_ENABLED=false`.** Otherwise the
  flag is unusable: closing the server to strangers would also lock out your own
  family. Closed now means "no new households", not "no new people".
- **Redeemed invites are kept, not deleted.** `accepted_by_user_id` is the only
  record of who admitted whom, which matters when the household *is* the
  authorisation boundary.
- **Still no roles, no admin, no per-user permissions inside a household** —
  everyone in it can do everything, exactly as under Q16. Being invited is the
  whole of the permission model.
  > ⚠️ **AMENDED by Q23 (2026-08-18):** this bullet only. A household now has a
  > **lead**, and inviting, revoking, removing a member and renaming are theirs
  > alone. Everything else here stands: no read-only members, no per-user
  > permissions, and nothing about the food is unequal between members.
- **Q16 stays true about the data model**: users share one household's library,
  plan and list. Nothing about scoping changed; every query already filtered on
  `household_id`, which is why this was an auth change and not a rewrite. Note
  that this also removes the blocker on multi-tenant hosting, which BACKLOG.md
  had filed under "the freemium split".

**Q20 — Password reset and account deletion: yes** (2026-07-25, prompted by
opening the repo and shipping through TestFlight). Both are App Store review
requirements for an app that creates accounts, and neither existed. Decisions:

*Deletion.*

- **`DELETE /auth/me`, confirmed with the current password**, in the body — a
  password in a query string ends up in access logs and proxy caches.
- **The last member out takes the household with them.** Its recipes, meals,
  plans, lists and cooked history are deleted. Nobody could ever reach that data
  again, so keeping it is hoarding rather than caretaking, and it is exactly what
  the person asked us not to do.
- **Anyone else leaving takes only themselves.** What they contributed belongs to
  the household, not to them: `Recipe.created_by`, `CookedEvent.created_by` and
  `HouseholdInvite.accepted_by_user_id` are all SET NULL, so "cooked 12×"
  survives the cook leaving. `household_invites.created_by_user_id` moved from
  CASCADE to SET NULL for the same reason — the record of who admitted whom
  should outlast the person who issued the invite.
- **Deletion is explicit and ordered, not delegated to cascades.** The
  `household_id` columns deliberately carry no `ondelete`, so Postgres refuses to
  drop a household while its rows survive; the order in `services/accounts.py` is
  load-bearing and doing it in code behaves identically on both engines.
- **No grace period and no soft delete.** A recoverable deletion is a different
  feature with different promises; this one means what it says.

*Reset.*

- **Plain SMTP, configured by env, not a provider SDK.** This is self-hosted by
  design: every relay speaks SMTP, while every SDK needs an account with one
  particular company. Unconfigured servers return 503 saying which variables to
  set, rather than pretending to send.
- **A typed code, not a link.** The same XXXX-XXXX-XXXX format as invites (Q19),
  so no web page has to exist and no deep link has to be registered. The backend
  serves an API and an app, not a website.
- **`POST /auth/password-reset` always returns 202** — unknown address, bounced
  email, doesn't matter. Anything else turns it into a way to ask "does this
  person have an account here?". Delivery failures are logged for the operator.
- **Reset tokens live in `auth_tokens` under `kind="reset"` and cannot
  authenticate.** `get_current_user` allow-lists `session` and `api`. Without
  that filter, receiving the email would be enough to read the household's data
  without ever setting a password — the codes hash to the same value the bearer
  path computes once separators are stripped.
- **Redeeming revokes every session token and returns a fresh one**, matching
  `POST /auth/password`. API tokens survive: rotating a password shouldn't
  silently break every AI client.

**Q21 — Ingredient names are folded to one identity: yes** (2026-07-29,
prompted by a shopping list showing "garlic" and "garlic cloves", "mint" and
"mint leaves" as separate lines). An ingredient's *name* is its identity key,
so two recipes describing the same food differently produced two ingredients
and two lines that could never merge. Decisions:

- **Fold at `get_or_create_ingredient`, not per client.** Every write path —
  JSON-LD ingest, an AI's `POST /recipes`, a meal's loose ingredient, an ad-hoc
  list add — already funnels through it. One place to fold means the answer is
  the same however the food arrived, and no client has to know the rules.
- **Fold only what doesn't change the shop.** Prep and size adjectives
  ("fresh", "grated", "large"), the "how much of the plant" nouns ("mint
  *leaves*", "garlic *cloves*", "*root* ginger") and plurals. Anything that
  changes which product you buy stays: "ground" coriander, "dried" oregano,
  "smoked" paprika, "minced" beef, "red" onion, "whole" milk. **A missed merge
  is a cosmetic annoyance; a wrong merge silently changes someone's
  shopping** — so when in doubt, the word stays.
- **This is Q13's hybrid, not Q17's abstention.** Unlike "is the posh one worth
  it", a plural is not a matter of household taste, so a table can settle it.
  What the table won't claim ("beef mince" vs "minced beef") goes to the AI via
  `GET /ingredients/duplicates` and `POST /ingredients/{id}/merge`, the same
  shape as an ❓ aisle.
- **Protected compounds keep the spelling they are bought under.** "chopped
  tomatoes" is a tin, not a tomato, and folding it to the singular would fix a
  duplicate while ruining the list ("2 tins chopped tomato"). Both spellings
  key to one row and it is stored plural. The protected list is seeded from the
  multi-word entries in the aisle table — an ingredient specific enough to have
  earned its own aisle is by definition its own product.
- **Detection reports facts, not guesses.** `GET /ingredients/duplicates` only
  groups names that fold to the same string. Looser heuristics were considered
  and rejected: "garlic" is a subset of "garlic bread", and same-aisle
  proximity would have proposed exactly the merges that lose someone's dinner.
- **Merging repoints, it does not recompute.** Recipe lines, loose meal
  ingredients and list lines all move to the survivor, carrying their
  `ListItemSource` rows, so a merged line still knows why it is there
  (principle 3) and its quantity is still the sum of its sources. Colliding
  lines combine their shop state pessimistically — ticked off only if *both*
  halves were, so an outstanding need resurfaces rather than being quietly
  bought.
- **The survivor's curation is untouched.** Aisle, staple flag and value tier
  are the household's decisions (Q17); a merge has no opinion about them.
- **No migration, and no backfill on deploy.** Existing rows keep their names
  and ids: a rewrite would change the identity of rows that iOS may hold
  queued offline operations against (Q11). The catalogue is cleaned up
  deliberately, through the merge endpoint, by someone who can see what they
  are merging.
- **Also fixed at the source: `<n> <food> <unit>`.** "3 garlic cloves" parsed
  as `×3` of an ingredient called "garlic cloves" while "2 cloves garlic"
  parsed correctly, so the same food arrived under two names *and* two units.
  The parser now lifts a trailing container word into the unit, except where
  it is load-bearing ("2 bay leaves" is not two leaves of bay).

**Q22 — Removing junk ingredients: a guarded DELETE, not a garbage collector**
(2026-07-29, prompted by BBC Food's dual-measure lines: "100g/3½oz vermicelli
rice noodles" parsed to quantity 100 g but name "/3½oz vermicelli rice
noodles" — the slash glued the imperial rendering onto the name — and the
junk rows it created had no way out, because the API had no ingredient
delete at all). Decisions:

- **Fixed at the source first.** The parser drops the "/imperial" tail
  (including compound "2lb 4oz" and triple "40g/1½oz/3 tbsp" forms) before any
  other parsing, keeping the exact metric figure rather than an
  `INGEST_CONVERSIONS` approximation of the rounded imperial one; the strip
  requires a metric unit before the slash, so real fractions ("juice of 1/2
  lemon") are untouched. The comma rule also stopped assuming prep notes only
  trail: "300g/10½oz cooked, peeled king prawns" used to name the ingredient
  "cooked"; the name is now the first comma segment that isn't purely
  preparation words ("peeled king prawns").
- **`DELETE /ingredients/{id}`, guarded like `DELETE /recipes`.** 404 for a
  row this household doesn't own, 409 naming what still references it (recipe
  lines, loose meal ingredients, shopping-list lines — archived ones too)
  while anything does. The 409 points at the merge endpoint (Q21), which is
  usually the better fix for a misparse of a real food: it repoints every
  reference onto the right ingredient and deletes the junk in the same stroke.
  Delete is for the leftovers nothing references.
- **No unreferenced-ingredient GC**, considered and rejected: "unreferenced"
  is not "worthless". An ingredient between uses still carries the household's
  aisle, staple flag and value tier — curation that is never guessed (Q17) and
  so must never be silently destroyed. Cleanup stays a decision someone makes,
  with the guard rails saying what it would break.

**Q23 — A household has a lead, and only the lead decides who is in it: yes**
(2026-08-18, prompted by issue [#52](https://github.com/marco308/meals/issues/52)
and by pricing the hosted tier per household rather than per seat). This
**amends Q19**, which said being invited was the whole of the permission model
and that nobody inside a household outranked anybody. That is still true of the
*food* and no longer true of the *guest list*. Decisions:

- **`households.lead_user_id`, set to whoever registered the household.**
  Existing households backfill to their earliest user, who is that person by
  construction: everyone else arrived later, through an invite. Nullable in the
  schema for two mechanical reasons — the household row is inserted before the
  user who will lead it exists, and `SET NULL` is what lets `accounts.py` delete
  a household's users before the household — but never NULL in practice.
  "Exactly one lead, always" is an invariant that module holds, not the schema.
- **The lead mints invites, revokes them, removes members and renames the
  household. Nothing else.** They cannot touch a recipe, plan, list or
  ingredient that any other member cannot; there is still no such thing as
  read-only membership. The reason is billing and only billing: hosted YAMP is
  £20/yr *per household*, so it needs one unambiguous answer to "whose card is
  this?", and the person paying should be the person deciding how many people
  are in it. Every future feature will be tempted to ask "should only the lead
  do this?" — the answer is no unless money is involved.
- **Leaving is everybody's own.** `DELETE /auth/household/members/{user_id}`
  with your own id, no permission needed. A household you could only get out of
  by deleting your account would be a worse trap than the one this whole issue
  exists to open, and Q20 exists precisely because that corner is unacceptable.
  Removal and leaving are one endpoint because they are one act with two
  callers; they are deliberately *not* one permission.
- **Nobody is deleted by being removed.** They keep their account, their
  password and every session and API token, and land in a new household of their
  own with nothing in it. `DELETE /auth/me` remains the only thing in the API
  that ends an account.
- **One write underneath all of it.** Leaving, being removed and redeeming an
  invite all move `user.household_id` and then collect the household behind them
  if nobody is left in it — `move_user_to_household`, built out of the two halves
  Q20 already needed. Tokens hang off `user_id` and every request reads the
  household off the user row, so nothing is revoked and nothing is copied.
- **`POST /auth/invites/redeem`, so leaving is not a one-way door.** Until now a
  code could only be spent at `POST /auth/register`: you could get out of a
  household and then had no way into any other without deleting your account and
  signing up again. Redeeming while signed in is the missing edge, and it is the
  *only* door that can destroy anything — leaving is refused when you are the
  household's only member, so it can never vacate one. Redeeming out of a
  household of one that still holds recipes needs `{"force": true}`, the same
  idiom as a re-parse that would discard someone's edits; a household nobody
  ever put anything in doesn't ask.
- **Amended 2026-09-25: giving up a household asks for the password.** Redeeming
  out of a household of one deletes it, which is the loss `DELETE /auth/me` asks
  a password for, and it asked for nothing but a bearer token. It now needs
  `password` in the body whenever the caller is the only member, empty
  household or not, and whenever they send `force`. The field is optional, so
  the request every client already sends is still well-formed, but for those
  callers it is the second non-additive change here, taken on the same terms as
  the lead one below: an installed build that joins from a household of one
  gets a 401 saying what is missing and has nowhere to type it until its next
  build. The 401 comes before the `force` 409, so that build is not first asked
  to confirm a loss it then cannot complete.
- **An invite speaks for the lead who issued it** (2026-09-25). Handing the lead
  on, leaving, being removed or deleting the account withdraws every unused code
  that member issued; otherwise a former lead could let themselves, or anyone,
  back in with a code kept from before. Redeemed invites stay: they are the
  record of who admitted whom.
- **A lead who deletes their account leaves one behind.** The role passes to the
  longest-standing remaining member automatically, because nobody is around to
  be asked and a household with a subscription and no lead is a support ticket.
  A lead who wants to *leave* has to hand over first — that one is refused with a
  409, because they are still there to decide.
- **Handing over needs no acceptance, for now.** While the lead only gates a
  guest list, `PATCH /auth/household {"lead_user_id": …}` taking effect
  immediately is a fair trade for keeping it simple. The day it carries a
  payment obligation, taking it on becomes something the other person has to
  agree to — a different endpoint, shipped with the billing work.
- **Tightening `POST`/`DELETE /auth/invites` to the lead is the first
  non-additive change this API has made**, and it is accepted with its eyes
  open. Build 16 onwards puts "Invite someone" in front of every member and
  those builds cannot be recalled, so a non-lead on an old build now gets a 403.
  It fails legibly — `APIError.server` carries the server's `detail` through
  `errorDescription` and `InvitesView` prints it — so the sentence names the
  lead and says to ask them. `MIN_IOS_BUILD` stays at 0: a readable refusal is
  not worth cutting off every install below the new build.
- **Members can still read `GET /auth/invites`**, and `GET /auth/household`
  lists everyone with their email. Who else is in the house, and who could still
  walk into it, is not the lead's private business — these people already share
  a recipe library, a plan and a shopping list.
- **No MCP tools.** All 29 are about food. Household admin is a settings screen,
  not something an assistant should be reaching for on someone's behalf.

**Q24 — Freezer stock: a tab of batches, not a merged tally** (2026-09-03).
Batch cooking (Q18) ends with portions in the freezer, and nothing remembered
them. `freezer_items` is one row per **batch** — a label, the portions left,
the date it went in, a note — scoped to the household like everything else.
Decisions:

- **A batch, not a count per dish.** Two batches of chilli frozen a month apart
  are two things to eat oldest-first; merging them into one number would lose
  the date that says which is which. Clients total by label when they want to.
- **The label is the record; the links are a courtesy.** `meal_id` /
  `recipe_id` say where a batch came from when it came from the app and are
  `SET NULL` on delete, so tidying the library never empties a freezer. Free
  text (both null) is for what never passed through a plan — half a lasagne
  from a friend, the stock.
- **Portions is what is left.** Taking one decrements; the row goes at zero, so
  the table *is* the freezer. No history of what was eaten from it: the cooked
  record already says what was made, and eating from the freezer is not a
  cooking, so it touches neither the plan nor the list.
- **Every add is a new batch, never a merge**, and the API says so — the
  shopping list merges because a line is one thing to buy; a freezer batch is
  one thing to eat.
- It is a limited resource (`freezer_items`, counted in batches) so the hosted
  ceiling story stays whole; unlimited by default like everything else.
- iOS has no freezer screen yet: the API is additive, so the web app and the
  MCP tools carry it until a build does.

**Q25 — Supermarkets know where they are; users' locations are never stored** (2026-09-27, #181/#182).
A saved supermarket can carry `latitude`, `longitude` and an optional
`radius_m`, so a phone standing in one can sort the list by that store's walk.
Decisions:

- **The store's location, never the user's.** The server has no field that
  could hold where a person is. Matching "am I in this store?" happens on the
  device and the position is discarded there.
- **iOS sets a location only from place search** (MapKit), which yields the
  shop's own coordinates, so the App Store label keeps Location as *not
  collected*. The web app may also use "Set to where I am now" (the browser's
  position, read once and saved as the store's), since it is no App Store
  surface; `PRIVACY.md` says both.
- **No geocoding, no map tiles.** The backend still makes no outbound request
  on a household's behalf, and the web app still loads nothing external.
- **The match is per phone.** "Active supermarket" stays one household-wide
  setting; a phone that recognises a store sorts for it locally rather than
  flipping the setting under somebody shopping elsewhere.
- **Both or neither, and a null radius means the default** (150 m, bounds
  50 to 1000 m), stored as null so the default can move. Clearing the location
  clears its radius.
- Assistants don't set locations (they have none to give); the MCP listing
  only marks a located store with 📍.

**Q26 — Opening registration: verify the address, limit the rate, reap what
never began** (2026-09-27, issue #122). Registration used to be opened only to
people the operator knew. A form open to strangers needs three things, and each
is worth having on any instance that leaves `REGISTRATION_ENABLED` on, not only
a commercial one.

- **Verification is a code, and only where one can be sent.** Registering emails
  a short code (`auth_tokens.kind="verify"`, 48 hours). It is redeemed signed
  in, and only counts for the account it was sent to, so guessing one means
  guessing your own behind the auth rate limit. Like a reset code it is never a
  credential: `deps.AUTHENTICATING_KINDS` is an allow-list and `verify` is not
  on it. On a server with no SMTP nothing is asked for, because nobody there
  could ever answer. Every account that predates this was backfilled as
  verified.
- **An unverified account may do everything except what reaches outward**:
  inviting (which sends a stranger into a household) and fetching a URL (which
  makes this server fetch a page of the caller's choosing, by ingest or
  re-parse). A URL already in the library fetches nothing and stays open.
  Refusing anything that stays inside the household would make signing up
  worse without making anybody safer. It is a plain 403 that says how to
  confirm, so every iOS build already in the wild shows it inline.
- **Starting a household is rate-limited per caller; joining one is not.** Per
  hour rather than per minute (the auth limit is brute-force protection and
  resets too fast to stop a household a minute), beside `deps.auth_rate_limit`
  rather than in `app/limits.py`, because it answers 429 on a window and not
  402 on a count. An invite is somebody vouching for the caller, so a family
  registering its phones from one router is never refused.
- **Reaping is for households that never began, and never without warning.**
  §5 of 08-freemium ("nothing is deleted") is about a household that lapsed and
  it stands. A household is reaped only when all of this holds: one member;
  nothing anybody made in it (a recipe, meal, plan, list *line*, ingredient,
  supermarket, cooked meal, freezer batch or invite; an empty list does not
  count, since opening the app makes one); no money ever involved, including a
  comp; and no credential made or used for `REAP_ABANDONED_AFTER_DAYS`. It is
  emailed once, and deleted `REAP_WARNING_DAYS` after the email went unless
  somebody signed in, which clears the mark. A relay failure marks nothing, so
  no household is reaped on a warning it did not get. Deletion is the same
  `delete_user` that `DELETE /auth/me` uses. Off unless the setting is given,
  like every number that could take something away on a self-hosted box.

**Q27 — OAuth for the remote MCP: a minimal authorization server in the API**
(2026-10-19, issue #8). claude.ai custom connectors sign people in with OAuth,
and asking somebody to mint and paste an API token is a poor first step. The
API becomes the authorization server for its own `/mcp` and nothing else; the
MCP server stays a resource server with no credentials.

- **Behind `OAUTH_ENABLED`, off by default.** Off, every `/oauth/*` and
  `/.well-known/oauth-*` route 404s and `/mcp` answers as it always has. On,
  `/mcp` without a token the API accepts is a real 401 naming the
  protected-resource metadata, which is what starts a client's sign-in.
  Personal API tokens work unchanged either way.
- **Tokens are rows we already have.** An access token is `auth_tokens.kind =
  "oauth"`, the one kind added to `AUTHENTICATING_KINDS`, so it is read by the
  same code path as an API token and reaches exactly what one does, including
  `household_id` scoping and the rule that it cannot mint another credential.
  A refresh token is `kind="oauth_refresh"` and is never a bearer. The code
  lives on the `oauth_grants` row (one per approval) and never in
  `auth_tokens`. Opaque throughout: no JWTs, no signing keys.
- **Client ID Metadata Documents first, registration second, and neither
  stores a client.** The MCP spec now prefers the document (the `client_id`
  is an HTTPS URL to the client's own metadata), and claude.ai's
  "Use Claude's published identity" is exactly that. It is fetched under
  recipe ingestion's public-address guard and cached for its own max-age.
  Dynamic registration is kept for older clients, but open registration
  vouches for nothing, so the registration is encoded into the client id
  rather than written to a table that would need a cap and an expiry. The
  consent screen says only what is checked: the host that served a document,
  and for everybody where the code will be sent.
- **The footguns are refused, one test each**: exact redirect URIs (only a
  loopback port may vary, RFC 8252), S256 only, codes single-use and two
  minutes long with a replay revoking what the code opened, explicit consent
  with the password every time (which also makes the form CSRF-proof), and
  every token bound to this server's `/mcp` (RFC 8707). `/oauth/authorize`
  and `/oauth/token` charge the auth rate limit; a success is refunded,
  because a client's servers exchange codes for everybody who connects
  through them.
- **Revocation follows the password.** Changing or resetting it ends every
  OAuth connection (each was approved by typing it), deleting the account ends
  them with everything else, and a client can disconnect itself at
  `/oauth/revoke`. API tokens still survive a password change, as before.

**Q28 — Metric underneath, spoons on top** (2026-10-25). The staples check
showed salt three times and black pepper three times: "to taste", 9 g and
25 ml are all metric under Q2, but a weight and a volume can't be added, and
an amount-less share started a line of its own. Meanwhile a cook measuring
½ tsp of chilli flakes was handed "2.5 ml". Decisions:

- **Storage stays metric, so every comparison stays metric.** Canonical
  amounts are still g, ml or a count of a natural unit. Nothing that adds,
  nets or merges ever reads anything else.
- **Teaspoons and tablespoons are accepted on the way in, and remembered.**
  `tsp`/`tbsp` (and their spellings) left `BANNED_UNITS`: they are stored as
  ml at UK measures (5 ml and 15 ml), and the line keeps a nullable
  `display_unit` ("tsp" or "tbsp") saying how it was written, taken from the
  unit as sent or else from the line's raw text. Cups, oz, lb, pints, quarts
  and sticks of butter are still refused with their conversion hint. **No
  fluid ounces, in or out**: the UK and US ones differ, and metric plus spoons
  is all anybody here measures with.
- **One formatter, on the server.** A recipe line's or a meal's loose line's
  `display` is the cooking form (`format_cooking_quantity`), and clients show
  it rather than each reimplementing it. Spoons are used when the line says
  so, or when an ml amount is 60 ml or less and lands on a quarter teaspoon:
  teaspoons below a tablespoon or when the recipe said teaspoons, tablespoons
  when they come out in halves, otherwise a tablespoon count plus teaspoons
  ("1 tbsp + 2 tsp"), with ¼ ½ ¾ fractions. Anything else stays metric, and
  weights are never shown as spoons. Editors reopen a spoon line in spoons, so
  saving it unchanged doesn't turn it into ml.
- **The shopping list stays metric** (or counts), because that is how things
  are sold. The staples check shows one row per staple and no amount, with the
  meals that need it; marking it low marks every line of it.
- **Weight and volume merge only when the food says how.** A table in code
  (`services/densities.py`, not a column a household edits) gives common foods
  a density and the dimension they are bought in, matched on a name's last
  words; every share of such a food is converted into that dimension before
  lines merge. A food with no entry keeps two lines, as before: a duplicate
  line is cheaper than a wrong total.
- **An amount-less share joins the food's line** ("salt to taste" onto
  "salt 9 g") and starts its own only when there is none; an amount takes over
  a line that had none, and a line left with only amount-less shares loses its
  unit again.
- **Hyphens are spaces in an ingredient's name**, so "extra-virgin olive oil"
  and "extra virgin olive oil" are one food.
- **Existing lists are rebuilt by an operator command**, `app.resync_lists`,
  run once after the release; recipes already stored had their spoon
  backfilled from their raw text by the migration. The playbook is v22, so
  assistants send spoons as written instead of converting them.

**Q29 — Cook mode: steps that know their ingredients, read aloud** (2026-10-25).
Following a recipe at the hob meant scrolling between a block of method text
and a list of ingredients with floury hands. Decisions:

- **The method stays one text field, and steps are derived from it on every
  read.** Every client already reads `instructions`, and the contract is
  additive-only, so `RecipeOut` gains `steps` beside it rather than replacing
  it. Numbering is stripped and a short line ending in a colon ("For the
  sauce:") heads the steps below it.
- **Which ingredients a step uses comes from the server first, by name.**
  `services/cook_steps.py` finds each food's name in the step (either number),
  or a shorter way to say it that no other food in the recipe shares: some of
  its words ("curry powder" for roasted curry powder), or the one word that
  says what it is ("onion" for red onion, never "red"; "bun" for brioche bun,
  never "burger" for burger sauce). That word is the last one, or the one
  before a cut or a shape ("chicken" for chicken thigh). A bare "sauce" or
  "paste" is the one being made, so it matches nothing. It runs on
  every server with no AI involved, which is why it is the baseline. Its
  limits are deliberate: no splitting an amount, no "the remaining
  ingredients", and an ambiguous word matches nothing rather than a guess. A
  food's whole amount goes on the first step that names it.
- **An assistant can do better, and the backend still never calls an LLM.**
  `PUT /recipes/{id}/steps` stores steps an assistant wrote, with per-step
  amounts, against a fingerprint of the method and the set of foods. Changing
  either makes them stale (`steps_outdated`), and the recipe falls back to
  matched steps rather than describing a recipe that no longer exists. The PUT
  must quote the fingerprint it read, so a recipe edited mid-write is a 409,
  not a silent mismatch. Steps point at the food (`ingredient_id`), not the
  line, because lines are recreated on every edit. Writing steps is
  annotation, not correction: it does not mark the recipe `edited`.
- **The household's assistant can be asked by webhook.** Settings takes a URL
  and bearer token (shaped for OpenClaw's `/hooks/agent`; anything that takes
  a JSON POST works). The cook-mode button sends one sentence, and an optional
  auto-prepare sends it after any edit that changes the fingerprint, debounced
  so a burst of saves is one message. The message carries ids and this
  server's address, never the recipe; the assistant reads and writes through
  the public API with its own credentials. Because the address is the
  household's, it gets ingestion's guard (https, public addresses, pinned
  dial), except for hosts the operator lists in
  `ASSISTANT_WEBHOOK_PRIVATE_HOSTS`; it needs a verified email (Q26); and a
  household is asked at most `ASSISTANT_REQUESTS_PER_HOUR` times an hour,
  because every message spends its own AI usage. The token is treated like the
  label printer's: never returned, logged or exported.
- **Speaking is the client's, with the server's words.** Each step carries
  `spoken`, with units, temperatures, ranges and fractions written out ("half
  a teaspoon", "200 degrees, or 180 degrees fan"), so every client says it the
  same way. The voice itself is the device's: the web app uses the browser's
  speech synthesis and the iPhone app the best installed system voice,
  premium first, as gymtrack's coach does.
- **Cook mode is its own screen, and it pins rather than re-sorts.** The
  current step's ingredients sit at the top with their amounts and the rest
  are dimmed below, so nothing jumps about while somebody is reading it.

**Q30: a meal can be made of freezer portions** (2026-11-01). "Put the mango
chicken from the freezer on the plan, with something to make it a meal" had no
answer: a meal was recipes plus loose ingredients, and planning the recipe a
batch came from would put everything it was made of back on the shopping list.
`meal_freezer_items` is a third kind of line in a meal, beside recipes and
loose ingredients: a freezer batch and how many portions of it. Decisions:

- **Nothing to buy, so it never reaches the list.** `services/shopping.py`
  reads recipes and loose lines and nothing else, and that is the whole
  mechanism. The sides that round the meal out (rice, a naan) are ordinary
  loose ingredients and are bought as usual.
- **The label is the record here too** (amending nothing in Q24, borrowing its
  rule). The batch's label is copied onto the line and `freezer_item_id` is
  `SET NULL`, because a batch is deleted when its last portion is taken, and
  the meal should still say what it was. `MealOut.from_freezer` carries
  `portions_left` and `frozen_on` while the batch exists and null after. Since
  `from_freezer` replaces the list, an eaten-up line is sent back as
  `{label, portions}` to keep it (only a label the meal already has), and the
  web editor sends the list only when the picks changed.
- **Planning and eating take nothing out.** Q24's "eating from the freezer is
  not a cooking" still holds: marking the meal cooked records the meal, and
  `POST /freezer/{id}/take` stays the act of taking portions out. Doing it
  automatically would need undo to put a deleted batch back, which is more
  than this needed; it can be revisited if people forget.
- **Additive.** `from_freezer` is an optional request field on `POST /meals`
  and `PATCH /meals/{id}` and a new response field. iOS ignores it until a
  build shows it, so an iPhone sees the meal and its sides without the 🧊 part.
  A meal with freezer lines is never reused by the duplicate check, the same as
  one with loose ingredients, and freezer lines count towards `meal_lines`.
- The playbook is v24: assistants make the meal with `from_freezer` and the
  sides, instead of planning the batch's recipe.

**Q31: a payment grants only what this server sells** (2026-11-13, #260). A
signed subscription event carrying a household id used to grant the paid tier
whatever product it was for, so a second product on the same processor account
that put `household_id` in its metadata bought this server's tier. Decisions:

- **The first item's price has to be an accepted one.** Accepted means
  `BILLING_PRICE_ID` plus `BILLING_ACCEPTED_PRICE_IDS`, a comma-separated list
  of older prices somebody is still paying. Stripe's is `items.data[0].price.id`
  (or the older `plan.id`), Paddle's `items[0].price.id`, Lemon Squeezy's
  `variant_id`, which is what `BILLING_PRICE_ID` names there. Anything else is
  `refused`, answered 200 and alerted on, like every deterministic refusal; an
  event naming no price is refused too, because a grant needs positive evidence.
- **Changing the price on sale is two settings, not one.** The old id moves to
  `BILLING_ACCEPTED_PRICE_IDS` in the same deploy, or every renewal on it is
  refused. This is the operator action the change needs before it ships.
- **Only a grant is checked.** A hold or an ending is never refused over its
  price: refusing to take something away keeps paid a household that stopped
  paying. A box that names no price at all (webhook-only) checks nothing.
- **A paused collection is a hold.** Stripe keeps a subscription `active` while
  `pause_collection` is set and rolls the period on with nothing paid, so it is
  treated like `paused` and `past_due`: outcome `unpaid`, expiry held to the event.

**Q32: a household may upload a recipe's photo, where the operator allows it**
(2026-11-19, #280). A recipe's picture used to be a link only, so a photo the
cook took had to be hosted somewhere first. #3 (copying every imported page's
image) stays declined; this is one photo somebody took and chose to upload.
Decisions:

- **Off unless the operator says so.** `RECIPE_PHOTO_UPLOADS_ENABLED`, published
  as `recipe_photo_uploads` on `/client-config` with `recipe_photo_max_bytes`.
  The hosted server leaves it off for now. Off later stops new uploads only.
- **In the database, in its own table.** The backups need no second path and
  every delete (recipe, household, account) takes the photo along. Nothing that
  reads a recipe loads the bytes: `image_uploaded` is an EXISTS.
- **The link is the secret.** An image view cannot send a header, so the photo
  is served without one at an unguessable URL written into `image_url`, and
  every client already out there shows it. "Private to the household" means
  "private unless somebody has the link", which the issue agreed to. The path
  is never logged and the token is not exported.
- **The server strips the metadata, whatever the client did.** Every segment but
  JFIF, ICC and Adobe goes, and anything after EOI, with no re-encode. The
  orientation tag goes too, so clients bake orientation into the pixels.
- **One recipe, one picture.** JPEG only, longest side at most 2048 px.
  Replacing makes a new URL and never counts against the `recipe_photos`
  allowance (unlimited unless configured). Linking another `image_url`, or
  null, deletes the upload; a reparse never replaces one. Uploads are online
  only, never queued like the shopping list.
- **An unverified account cannot upload** (amending Q26's list of things that
  reach outward): an upload makes this server publish a file at a link.
- **The export carries the photos as base64**, since a link back to the server
  you are leaving is not your data.
- **The iPhone picker waits for the privacy work.** An app that can upload
  photos has to say so in its App Store privacy details and on `/privacy`, even
  against a server with uploads off, so the build that adds the picker ships in
  a release lined up with those changes.
- The playbook is v25: assistants ask before replacing or removing a photo
  that says `image_uploaded: true`, since that deletes somebody's own photo.

**Q33: signing in through the operator's identity provider** (2026-11-19,
#93). Self-hosters who run single sign-on for everything else on the box expect
this to join in, and an account that signs in that way needs no SMTP for a
password reset. This server is the relying party here, the mirror of Q27 where
it is the authorization server. Decisions:

- **A second front door, not a second credential.** Every trip ends in the same
  `kind="session"` token a password login mints, so iOS, the MCP server and API
  tokens are untouched and `AUTHENTICATING_KINDS` stays as it was. Behind
  `OIDC_ISSUER` + `OIDC_CLIENT_ID`, off by default, and every `/auth/oidc/*`
  route 404s when off. `GET /client-config` publishes `oidc_enabled` and
  `oidc_provider_name`, so an older client never shows a button.
- **Identity is `(issuer, sub)`, in `user_identities`.** OpenID Connect
  promises only that `sub` is stable; an email claim can change and on some
  providers was never checked. The address fills in a new account and decides
  nothing else. An address that already has an account is refused, never
  joined: its owner signs in with the password and links from Settings, which
  needs a signed-in session (never an API token, since it adds a way in).
- **A first sign-in is a registration (Q19 unchanged).** A household of its
  own, or the household of an invite code the person gave before leaving for
  the provider; `REGISTRATION_ENABLED`, the signup rate and the instance
  ceilings all apply exactly as they do to `POST /auth/register`.
  `email_verified` from the provider is believed (the operator chose it); an
  address it doesn't vouch for is confirmed by code as Q26 does.
- **Nothing secret in a URL, and a trip finishes only where it started.** The
  flow row (`oidc_flows`) holds the state and nonce (hashed / compared), the
  PKCE verifier, and a hash of a cookie bound to the browser; a return in any
  other browser is refused, which is what stops somebody signing a victim in as
  themselves. The callback leaves a one-time, two-minute handoff instead of a
  token, and the web app trades it (`POST /auth/oidc/complete`) in the same
  browser.
- **Every token check is a test**: signature by a published key (one refetch
  for a rotation, at most once a minute), never `none`, HMAC only on the client
  secret and only if the provider says so, `iss`, `aud`, `azp`, expiry and the
  nonce. The issuer in the discovery document must match the setting exactly.
  The provider is the operator's, so it gets a deadline and a size cap but no
  public-address guard.
- **No password is a real state, not a sentinel.** `users.password_hash` is
  nullable. Password login never matches it. What a password confirms
  (deleting the account, the household-collecting move, setting a first
  password) is confirmed instead by a session minted in the last ten minutes by
  a trip made for it (`POST /auth/oidc/reauth`, sent with `prompt=login` and
  `max_age=0`). Those only ask, so the trip is refused unless the ID token's
  signed `auth_time` is newer than its start, and an ordinary sign-in confirms
  nothing however recent it is. A provider that never sends `auth_time` can't
  confirm anything; a reset code is the way round. A reset code
  still sets a password: the way back if the operator ever turns the provider
  off. Unlinking is refused while it would leave no way in.
- **The MCP consent page (Q27) offers it too, and coming back approves
  nothing.** A person already signed in at the provider may be sent straight
  back, so the return lands on a page naming who signed in that still has to
  be approved, with the trip's handoff in the form: the CSRF protection the
  password gave the original form. Nobody is signed up from that page.
- **iOS makes the same trip, bound by a secret instead of a cookie** (#286,
  build 37). The provider's page runs in an `ASWebAuthenticationSession`,
  which shares no cookies with the app's `URLSession`, so `POST
  /auth/oidc/start` (and `/reauth`, `/link`) takes `client: "ios"` with the
  SHA-256 of a secret the app keeps, and `POST /auth/oidc/complete` wants the
  secret itself: only the app that started a trip can finish it. Those trips
  return to `yamp://sso/<handoff>`, fixed by `client` and never a URL the
  caller sends, which would make the server an open redirector. The scheme is
  deliberately not registered in Info.plist, so only the waiting session can
  catch it. A passwordless account deletes itself, sets a first password and
  leaves a household behind it through `reauth`, which is what guideline
  5.1.1(v) needs. Guideline 4.8 doesn't ask for Sign in with Apple here: the
  provider is the server operator's own account system, not a social login,
  and the button exists only where that operator configured one.

**Q34: amounts in the method, drawn and never saved** (2026-12-30). Finding
the right line of the ingredients list for the step in hand was still fiddly on
the recipe page, which has to work by itself for anyone not in cook mode.
Filtering the list by tapping an ingredient was considered and dropped: it is
a tap per food, and the eyes still leave the step. Decisions:

- **Brackets beside the food's name, worked out on every read.** `RecipeOut`
  gains `method`: the lines of `instructions`, cut into parts where an amount
  belongs (`services/method_amounts.py`). `instructions` is untouched, because
  an amount written into it would be wrong after the next edit. Parts rather
  than offsets, because Python, JavaScript and Swift count characters
  differently and an emoji would move the bracket.
- **A wrong amount is worse than none.** One bracket per food, on its first
  mention. None at all when the method uses the food in parts ("half the",
  "the remaining"), states an amount itself anywhere, or the recipe lists the
  food on two lines. Nor for one of something ("the pork chop (×1)"), a food
  that names something else ("garlic dipping sauce", "lemon tahini") or one in
  a step's label ("Lemon finish: …"). The cost is a few fair short names,
  "the Worcestershire" for one, that now show nothing.
- **An assistant's steps (Q29) are what a split amount comes from.** Each
  amount goes on the words its step was written from. A step reworded past
  finding shows only foods used all at once.

