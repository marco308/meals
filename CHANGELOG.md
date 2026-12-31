# Changelog

What has shipped, and what has only been written.

This repo ships two things on two different clocks, so they get two changelogs:

- **The server** (backend API, MCP server, skill and prompt pack) ships when
  `make deploy` runs. Its releases are the dated sections below, and "released"
  means *live on the deployment*, not *merged to main*.
- **The iOS app** ships one build at a time and can never be recalled once it
  reaches TestFlight, so every build gets a row in
  [ios/CHANGELOG.md](ios/CHANGELOG.md) recording where it got to.

Anything merged but not yet deployed lives under **Unreleased**. If you are
about to deploy, that section is the release note.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The API contract is additive-only (see CLAUDE.md), so **Removed** and
**Changed** entries for response fields should be rare enough to be alarming.

## Unreleased

Nothing yet.

## 2026-12-31: twenty-nine bug fixes

Released as **1.19.0**. **One migration** (`e5b90c3f7a16`): one active shopping
list per household, kept by an index. A household with two keeps the older, the
one the app shows, and the other's lines move onto it with their ids. Safe under
a start-first rollout. One new endpoint. The iPhone app's fixes (#347 to #353,
and its halves of #322 and #338) wait for its next build.

### Added

- **`POST /freezer/{id}/add`** puts more portions in a batch, whatever the count
  is by then. The web's "+1" uses it, so it can't undo somebody else's change.

### Changed

- **An assistant asks which one you mean.** A blank name, or one that fits
  several things, is refused with the candidates listed, where the MCP tools
  used to act on the first match. Ids are accepted. `update_meal` changes
  nothing if something it is told to remove or scale isn't in the meal (#320).
- **A quick-recipe filter leaves out recipes with no times** (#333).

### Fixed

- **Shopping list.** Adding a staple, or something marked "already have", shows
  it (#322). An add replayed after "Finish shop" no longer comes back on the new
  list (#323). On the web, "6 eggs" and "2 red onions" are read as counts (#338).
- **Two people at once.** Freezer counts, cooked meals and "Finish shop" are
  settled by the database, so neither phone's press is lost or counted twice
  (#324). Somebody joining a household as its last member leaves is not deleted
  with it (#325).
- **Recipes.** Reparsing keeps an edit saved while the page was being read
  (#321). Searching for "%" or "_" finds just that (#333).
- **Accounts.** A sign-in through an identity provider that a limit refuses goes
  back to the app with the reason (#327). Coming back after the warning email
  saves an unused account, even if you sign straight out (#328).
- **Billing.** A second subscription is refused for as long as the first is open
  (#326). A webhook's change and its ledger row are one commit, and dunning
  records each email as it goes (#331).
- **Three requests that were a 500** are a 401, a 400 and a 422: a token revoked
  mid-request, very deeply nested JSON, and text holding a NUL (#332).
- **Backups.** A weekly copy whose upload failed is sent again on the next run,
  and a failed run cleans up after itself (#335).
- **The web app.** Slow pages can't draw over the one you moved to (#339),
  failures say so and can be retried (#340), dialogs and forms no longer hang or
  submit by accident (#341), renaming a meal keeps its scale (#342), a demo link
  makes no account on an ordinary server (#343), adding and copying work over
  plain http (#344), a new assistant token keeps automatic preparation on
  (#345), and a phone can sign out, with names for screen readers (#346).
- **Method amounts match a food by what it is**, not by any word of its name, so
  "sauce" alone no longer picks one (#365).

## 2026-12-30: amounts in the method

Released as **1.18.0**. **No migrations.** One new response field.

### Added

- **A recipe's method says how much, where it says what.** On the web, "Pour in
  the cider" reads "Pour in the cider (100 ml)", on the first mention of each
  food. The saved method is unchanged, so a corrected quantity shows at once.
  Foods used in parts ("half the butter") get no bracket unless your assistant
  has prepared the recipe's steps, which carry an amount for each. The API
  serves it as `method` on a recipe, ready for the iPhone app to use.

### Fixed

- **Cook mode matches accented words.** "Tomato purée" in a step is now the
  tomato puree in the ingredients, not the chopped tomatoes.

## 2026-12-30: a readable multiplier

Released as **1.17.1**. **No migrations.** The iPhone app has the same fix
waiting for its next build.

### Fixed

- **A scaled recipe's badge is rounded.** One portion of a recipe for six read
  "×0.16666666666666666" on the meal page; it now reads "×0.17". The stored
  scale, and so the shopping list, is unchanged.

## 2026-12-30: a new list that keeps what you didn't get

Released as **1.17.0**. **No migrations.** **Playbook v27.** One new endpoint.

### Added

- **Start a new list without losing what you didn't get.**
  `POST /shopping-list/clear-basket` archives what was ticked off and moves the
  unticked lines to the new list, still attached to the meals that need them.
  "Already have it" lines and staples nobody marked as low are archived with
  the shop. On the web, "New list" offers that or a blank list, which is what
  "Finish the shop" always did (`POST /shopping-list/archive`, unchanged).

### Changed

- **The assistant's `finish_shop` keeps unticked items by default.** Pass
  `keep_unbought=false` for a blank list.

## 2026-12-22: security fixes, reordering a recipe, and single sign-on for iOS

Released as **1.16.0**. **Two migrations** (`807a17bc37c9`, then
`c1f7a93e5d28`), each one nullable column and safe under a start-first rollout.
**Playbook v26** (unchanged).

### Security

- **Confirming with the identity provider now checks that you signed in again.**
  Deleting an account that has no password, setting its first password, or
  leaving a household that would go with it needs a login the provider says
  (`auth_time`) was made for it. Signing in normally no longer counts.
  **Operators using single sign-on:** the provider has to include `auth_time`
  in its ID tokens, or those three things need a password set with a reset code.
- **Exports can't use up the database connections.** `GET /household/export`
  runs one at a time per household and three at a time per server, answering
  `429` with `Retry-After` beyond that, and a download nobody has read from for
  a minute is dropped.

### Added

- **The server side of single sign-on in the iPhone app** (#286, #309).
  `POST /auth/oidc/start`, `/link` and `/reauth` accept `client` and
  `app_verifier_hash`, and `POST /auth/oidc/complete` accepts `app_verifier`,
  so an app can make the trip bound by a secret instead of a cookie.
- **Reordering a recipe's ingredients on the web** (#278, #310).

### Changed

- Dependency updates.

## 2026-11-23: a public demo, and editing a recipe over MCP

Released as **1.15.0**. **No migrations.** **Playbook v26.** One new endpoint,
`POST /demo/fill`, which only exists on a demo server.

**Operator settings, all optional and off by default:** `DEMO_MODE`,
`DEMO_DATA_FILE` and `DEMO_HOUSEHOLD_TTL_HOURS`, for running a public demo.
Never set `DEMO_MODE` on a server with real households: on a demo server
every household is deleted after a day. Nothing changes on a server that sets
none of them.

### Added

- **A public demo server** (`demo-meals.marcuslab.uk`). With `DEMO_MODE` on,
  the web app's sign-in card offers "Try the demo" (and `#/demo` goes straight
  in): it registers an ordinary account through `POST /auth/register`, so every
  signup guard applies, then `POST /demo/fill` puts the demo recipes, meals,
  plan and a shopping list from `DEMO_DATA_FILE` into that new, empty household
  through the public API. The visitor is shown the made-up email and password,
  so they can also sign in from the iPhone app or connect an AI. An hourly task
  in the app deletes every household older than `DEMO_HOUSEHOLD_TTL_HOURS`
  (24); `python -m app.demo` does the same by hand and refuses to run anywhere
  `DEMO_MODE` is off. `GET /client-config` publishes `demo_mode`, and the
  assistant webhook is refused on a demo server.

- **Editing a recipe over MCP.** A new tool, `update_recipe(recipe, ...)`,
  wraps `PATCH /recipes/{id}` so an assistant can correct a badly parsed
  recipe in place: title, servings, prep and cook minutes, instructions, tags,
  image_url and the whole ingredient list (in `submit_recipe`'s shape). Only
  the fields passed are sent; `ingredients` and `tags` replace the whole list,
  and `""` clears the method or the photo. Until now the only route was to
  detach, delete, resubmit and reattach, which lost the recipe's cooked
  history. Like any edit it marks the recipe as edited, so `reparse_recipe`
  then needs `force`, and a meal on the active plan re-syncs the shopping
  list. That takes the server to **37** tools (README and the marketing page
  had stayed at 34 since three earlier tools landed).

## 2026-11-19: recipe photos and single sign-on

Released as **1.14.0**. **Two migrations** (`e4a1c7b92f30`, then
`a5b027b21de0`), both additive and safe under a start-first rollout, and the
second rebuilds `users` on SQLite. **Playbook v25.** Decisions Q32 and Q33.

**Operator settings, all optional and off by default:**
`RECIPE_PHOTO_UPLOADS_ENABLED` and `RECIPE_PHOTO_MAX_BYTES` for photo uploads;
`OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_PROVIDER_NAME`,
`OIDC_SCOPES` and `OIDC_TIMEOUT_SECONDS` for signing in through an identity
provider. A server that turns either on should set `PUBLIC_URL`. Nothing
changes on a server that sets none of them.

### Added

- **Recipe photo uploads** (#280, #284, Q32). Where the operator allows it,
  `PUT /recipes/{id}/photo` stores one JPEG per recipe with its metadata
  stripped, served at an unguessable link that `image_url` points to;
  `DELETE /recipes/{id}/photo` removes it. `/client-config` publishes
  `recipe_photo_uploads` and `recipe_photo_max_bytes`, recipes gain
  `image_uploaded`, and the household export carries the photos. Deleting a
  recipe, a household or an account takes its photos. The iPhone picker comes
  separately.
- **Signing in through the operator's own identity provider** (#93, #285,
  Q33): Authentik, Authelia, Keycloak, Pocket ID or anything else that speaks
  OpenID Connect, beside email and password. Every sign-in ends in the same
  session a password login gets, so iOS, MCP and API tokens are untouched.
  People are matched by the provider's subject, never by email; a first
  sign-in is a registration under Q19's rules; an address that already has an
  account is refused, and its owner links the provider from Settings.
  `/client-config` publishes `oidc_enabled` and `oidc_provider_name`. The web
  app has the buttons, a Signing in card in Settings, and the OAuth consent
  page for `/mcp` offers the provider too. The iPhone app doesn't yet (#286).

### Changed

- **An account can have no password.** One made through the identity
  provider confirms deleting itself, setting a first password and leaving a
  household that would be deleted behind it with a fresh sign-in there
  (`POST /auth/oidc/reauth`) instead. `UserOut` gains `has_password`, and the
  `password` and `current_password` fields on those requests are now optional
  (still required of every account that has a password).
- **Assistants ask before replacing or removing an uploaded photo**
  (playbook v25).
- Dependency updates (#282, #283), and `pyjwt[crypto]` is now a direct
  dependency, credited in `/credits`.

## 2026-11-16: Italian recipe imports

Released as **1.13.1**. No migration, **playbook v24** (unchanged).

### Fixed

- **Italian recipe imports keep their amounts** (#277, thanks [Simone Fassio](https://github.com/SimoneFassio)).
  GialloZafferano-style lines with the amount after the food ("Patate 300 g",
  "Uova 8", "Cipolle ½") import as the amount and the food, and "q.b." lines
  as a name with no amount. Decimal commas ("Latte 0,5 l"), "un"/"mezzo"
  before a unit, and `foglia` and `bicchiere` parse too. Any language gets a
  trailing amount ("Chicken stock, about 500 ml"), except one joined by
  "plus", "or" or "and". A pan size in a recipe's yield ("tortiera da 24 cm")
  is no longer read as its servings.

## 2026-11-13: security review

Released as **1.13.0**. No migration, **playbook v24** (unchanged). Decision
Q31. Every item below came out of the security review of 1.12.0.

**Operator settings, all optional:** `PUBLIC_URL` (and `MEALS_PUBLIC_URL` on a
separate MCP container), `BILLING_ACCEPTED_PRICE_IDS`,
`BILLING_RATE_LIMIT_PER_HOUR`, `MAX_REQUEST_BODY_BYTES`,
`EMAIL_VERIFICATION_MAX_SENDS`. A server that sells must list in
`BILLING_ACCEPTED_PRICE_IDS` every older price a live subscriber is still on,
or their renewal is refused.

### Added

- **`POST /auth/logout`** (#256) ends the session that calls it, or every
  session of the account with `{"everywhere": true}`. Web and iOS sign-out
  call it without waiting on it. API tokens and OAuth connections are not
  touched.

### Security

- **A billing grant is for what this server sells** (#260, Q31). A
  subscription whose price is neither `BILLING_PRICE_ID` nor in
  `BILLING_ACCEPTED_PRICE_IDS` grants nothing and is counted `refused`. Only
  grants are checked, never a hold or an ending.
- **Stripe's paused collection is a hold**, like a missed payment: nothing
  more is granted and the expiry is held to the event.
- **Two billing events delivered together apply in order.** The ordering
  check and its write are one conditional update, with the household row
  locked on Postgres.
- **Checkout and the billing portal share a per-household hourly limit**, 10
  unless `BILLING_RATE_LIMIT_PER_HOUR` says otherwise (0 turns it off).
- **OAuth refuses a bad authorization request on its own page** (#250) rather
  than redirecting to the client with an error, client names lose control and
  bidi characters, and a redirect URI with whitespace or a backslash is
  refused.
- **A refresh token used twice revokes its grant** (#251), outside a
  ten-second window for a client retrying a lost answer. `client_id` is now
  required on refresh; only MCP OAuth clients call it, and they send it.
- **Mail to an unverified address carries no text the caller chose** (#253),
  verification codes can be resent at most `EMAIL_VERIFICATION_MAX_SENDS` (5)
  times, and a second reset request within a minute sends nothing new.
- **Rate limiter buckets are let go** once their window empties, IPv6 callers
  are counted per /64, and the signup limit answers 429 before it would
  answer 409 (#254, #255).
- **Security headers on every response** (#258): `nosniff`, frame denial and
  `Referrer-Policy: no-referrer`. HSTS stays with the reverse proxy.
- **A recipe's source is a link only when it is http(s)** (#257), on the web
  and on iOS.
- **Smaller items** (#261): the compose file publishes the API and MCP on
  loopback unless `BIND_ADDR` says otherwise, `.dockerignore` keeps secrets out
  of the build context, the backup image runs as uid 1000, `app.dunning`
  prints ids unless `--verbose`, recipe tags are fitted to 50 characters, and
  the MCP http mode can never fall back to an env token.
- **The release path** (#259): tags must point at main, every action is pinned
  by SHA, images carry build provenance, and the Python and uv base images are
  pinned by digest.
- **Dependencies**: soupsieve 4.0, opentelemetry-api 1.45.2 and dnspython
  2.9.2 for Dependabot alerts.

- **`PUBLIC_URL` pins the server's origin** (#252). Set, the OAuth metadata,
  the resource a grant is bound to, billing checkout and portal return URLs,
  `/skill`, `/prompt-pack` and the MCP 401 are built from it instead of from
  request headers a proxy may let a caller choose (`MEALS_PUBLIC_URL` on a
  separate MCP container). Optional, so nothing refuses to boot; a server with
  OAuth or a checkout logs `config.public_url_unset` at startup until it is
  set. Those responses now also carry `Cache-Control: no-store`.
- **A request body has a ceiling**, 1 MB unless `MAX_REQUEST_BODY_BYTES` says
  otherwise (0 turns it off). A larger one is a 413 before it is read. A 422
  now shows a sample of the input it refused instead of all of it.
- **Cook-mode steps cost what the method's length says, and no more.** A
  pattern that was quadratic in a run of spaces is linear, ingredient matching
  no longer multiplies a step by every name in the recipe, and steps are read
  from the first 50,000 characters of a method.
- **The billing webhook checks the signature before it parses the body**, and a
  body nested too deep to parse is a counted 400 instead of a 500.

### Fixed

- **Ingested ingredient lines keep the exact metric figure when the imperial
  one comes first** (#206): "1 cup/200 grams sugar" and "2 cups (240g) flour"
  are 200 g and 240 g, not an approximation in ml. A bracket counts only when
  it holds nothing but a metric amount.
- **More amount and unit shapes parse** (#207): a size or "heaped" between the
  amount and the unit ("4 medium cloves garlic", "1 heaped tbsp mustard"), a
  unit with no amount ("pinch of salt" is one pinch), "2 to 3 tablespoons",
  "1-1/2 cups", "¼ c.", and `punnet` as a natural unit. Thirds are rounded
  after converting, so ⅓ cup is 80 ml.
- **Names keep only the food** (#208): "thumb-sized piece ginger" is one
  ginger, "boneless, skinless chicken thighs" no longer comes out as
  "boneless", "cornflour / cornstarch" is cornflour, and nested brackets come
  out whole.

## 2026-11-01: meals from the freezer

Released as **1.12.0**. One additive migration (`37f6e1113037`), **playbook
v24**. Decision Q30.

### Added

- **A meal can be made of freezer portions.** `POST /meals` and
  `PATCH /meals/{id}` take `from_freezer: [{freezer_item_id, portions}]`, and
  every meal now returns `from_freezer` (label, portions, and the batch's
  `portions_left` and `frozen_on` while it is still in the freezer). Those
  portions put nothing on the shopping list; the sides that make it a full
  meal are loose ingredients and are bought as usual. Planning or cooking the
  meal takes nothing out of the freezer.
- MCP: `create_meal(from_freezer=...)`, `update_meal(add_from_freezer=...,
  remove_from_freezer=...)`, and `get_plan` shows the 🧊 portions.
- Web: the meal editor lists the freezer to pick portions from, and the meal
  page, the meal list and the plan show them. iOS shows the meal and its sides
  but not the freezer part until a build does.

## 2026-10-26: cook mode

Released as **1.11.0**. One additive migration (`d2f6a8c41e93`), **playbook
v23**. Decision Q29.

### Added

- **Cook mode.** Every recipe now carries `steps`: its method as steps, each
  with the ingredients it uses and an amount, plus a `spoken` form for reading
  aloud ("200 grams", "half a teaspoon"). The server matches ingredients by
  name; an assistant can write better steps with split amounts through
  `PUT /recipes/{id}/steps` or the new `annotate_recipe_steps` MCP tool
  (`get_cook_steps` reads what it needs). Steps an assistant wrote last until
  the method or the ingredients change.
- The web app's **Cook it** button: one step at a time, its ingredients pinned
  beside it, the rest ticked off as they are used, read aloud in the best
  voice the browser has, screen kept on. iOS build 36 has the same.
- **Your assistant** in web Settings: a webhook (shaped for OpenClaw's
  `/hooks/agent`) that cook mode can ask to write a recipe's steps, and
  optionally asks after every edit. It sends the recipe's id, never the
  recipe; only public https addresses unless the operator lists a host in
  `ASSISTANT_WEBHOOK_PRIVATE_HOSTS`.
- `current_ios_build` is 36, so older installs are told about the cook-mode
  build.

### Fixed

- Ingredient lines written the BBC Good Food way import as the food they name
  (part of #208). "400g can chopped tomatoes" is no longer the food "can
  chopped tomato", which never shared a list line with the tin. Prep after the
  food with no comma ("1 orange juiced", "100g feta crumbled") leaves the name.
  "2 garlic cloves crushed" is counted in cloves, not items. "Juice of 1
  lemon" and "zest and juice 1 lemon" buy one lemon.

## 2026-10-25: the list re-sync runs on Postgres

Released as **1.10.1**. No migrations, **playbook v22**.

### Fixed

- `app.resync_lists` failed on Postgres ("could not identify an equality
  operator for type json"): it selected whole meal rows `DISTINCT`, which
  Postgres can't do over the json `slots` column. It now selects ids. SQLite
  never minded, which is why the tests passed.
- The `docker exec` examples for `app.resync_lists` and `app.merge_meals` now
  set `DATABASE_URL` from the secret, as the service's own command does.

## 2026-10-25: metric underneath, spoons on top

Released as **1.10.0**. Decision Q28. **Playbook v22.** One
migration, additive (`display_unit` on recipe and meal lines, backfilled from
each recipe line's own text). After deploying, run the one-off re-sync so
the live list is rebuilt by the new merge rules:
`.venv/bin/python -m app.resync_lists` to see what would change, then again
with `--apply`.

### Added

- **Teaspoons and tablespoons are accepted** wherever a quantity is (`tsp`,
  `tbsp` and their spellings). They are stored as ml (5 and 15) like any
  volume, and the line remembers the spoon: `display_unit` on recipe lines and
  a meal's loose lines. An assistant or the ingest parser that converted to ml
  but kept the words ("1 tsp sea salt") gets the spoon remembered too.
- **Recipe and meal lines read in spoons for cooking.** `display` shows small
  volumes as spoons ("½ tsp", "2½ tsp", "1 tbsp + 2 tsp") rather than "2.5 ml";
  past 60 ml it stays metric unless the recipe said spoons. Weights are never
  shown as spoons.
- **One shopping-list line per food where the food allows it.** A food with a
  known density (salt, pepper, spices, oils, flour, sugar, butter, honey,
  mustard and so on, `services/densities.py`) has every share converted into
  the unit it is bought in before lines merge, so "salt 9 g" and "salt 25 ml"
  are one line of 39 g. A share with no amount ("salt to taste") joins the
  food's line instead of starting one, and an amount takes over a line that
  had none.
- `app.resync_lists`, an operator command that re-syncs live lists after the
  merge rules change.

### Changed

- **Ingredient names fold hyphens to spaces**, so "extra-virgin olive oil" and
  "extra virgin olive oil" are one food. Rows already stored with a hyphen show
  up in `GET /ingredients/duplicates` to be merged.
- **The staples check shows one row per staple, with no amount**, in the web
  app and the MCP server's `need_staple`, which now marks every line of the
  staple rather than refusing a name with two lines. iOS does the same from the
  next build.
- `tsp`/`tbsp` left the units the API refuses; cups, oz, lb, fl oz, pints,
  quarts, gallons and sticks of butter are still refused with their conversion.

### iOS (next build)

- The staples check folds a staple's lines into one row with no amount;
  marking it low marks every line.
- The recipe and meal editors offer `tsp`/`tbsp`, and reopen a spoon line in
  its spoons, so saving it unchanged keeps them. Builds before this one still
  refuse spoons at the field (stricter than the server, so nothing is lost).

## 2026-10-25: stop trusting the leaked emSign CA

Released as **1.9.1**. No migrations, nothing in the API or the skill changed,
so this is still **playbook v21**.

### Security

- **The images no longer trust emSign ECC Root CA - G3.** Private keys for
  eight eMudhra intermediates under it are recoverable, so anyone could forge
  a certificate the API or the MCP server would accept when fetching a recipe
  page or calling the API
  ([advisory](https://discuss.python.org/t/information-for-python-users-regarding-emudhra-emsign-ca-certificate-security-incident/109576)).
  The api and mcp images are now built on `python:3.13-slim-bookworm` with the
  uv binary copied in (uv 0.13), instead of the `ghcr.io/astral-sh/uv`
  combined image, whose tag had stopped being rebuilt and still shipped G3,
  pip 25.3 and uv 0.9.30. The system store no longer has G3, pip is 26.2.2,
  and `certifi` is 2026.10.23
  ([#230](https://github.com/marco308/meals/pull/230)).
- **Dependabot alerts**: PyJWT 2.15.1 and Mako 1.4.3
  ([#227](https://github.com/marco308/meals/pull/227)), opentelemetry-api
  ([#230](https://github.com/marco308/meals/pull/230)).

## 2026-10-19: sign in to the MCP with OAuth

Released as **1.9.0**. One additive migration (a new `oauth_grants` table and
a nullable `auth_tokens.grant_id`), so it is safe while the old task is still
serving. Nothing in the skill changed, so this is still **playbook v21**.

### Added

- **OAuth for the remote MCP**
  ([#223](https://github.com/marco308/meals/pull/223), issue
  [#8](https://github.com/marco308/meals/issues/8)). With `OAUTH_ENABLED=true`
  the API is the authorization server for its own `/mcp`, so a claude.ai
  custom connector (or Claude Code) can be given just the URL and sign
  somebody in with their YAMP email and password, instead of them minting and
  pasting an API token. Client ID Metadata Documents ("Use Claude's published
  identity") and dynamic client registration are both supported, and neither
  stores a client. PKCE `S256` only, exact redirect match, single-use
  two-minute codes, tokens bound to this server's `/mcp`, and a password
  change, password reset or account deletion revokes every connection. An
  MCP container run on its own needs `MEALS_MCP_OAUTH=1` as well; the one
  built into the API follows `OAUTH_ENABLED` by itself.
  **Off by default**: with it unset every `/oauth/*` and
  `/.well-known/oauth-*` route 404s and `/mcp` behaves exactly as before.
  Personal API tokens keep working either way.

## 2026-10-13: recipe photos over MCP

Released as **1.8.1**. No migrations, and nothing in the API changed.
Guidance changed, so this is **playbook v21**.

### Added

- **Recipe photos over MCP**
  ([#219](https://github.com/marco308/meals/pull/219)). `submit_recipe` takes an optional `image_url`,
  which `POST /recipes` always accepted, so a recipe an assistant saves by hand
  no longer shows the 🍳 placeholder. A new tool, `set_recipe_image(recipe,
  image_url)`, sets or replaces the photo on a recipe already in the library
  (by title or id) and removes it when given `""`, taking the server to **34**
  tools. It PATCHes only `image_url`: an absent key leaves the photo alone and
  an explicit `null` clears it, as `PATCH /recipes/{id}` already did. Like any
  edit it marks the recipe as edited, so `reparse_recipe` then needs `force`.
  The skill and prompt pack say what a usable URL is: a direct https link to
  the image file that anyone can load, never the recipe page.

## 2026-10-01: freezer labels

Released as **1.8.0**. One additive migration (`households.label_printer_token`).
Guidance changed, so this is **playbook v20**. Announces iOS build 35.

### Added

- **Print a label for a freezer batch**
  ([#213](https://github.com/marco308/meals/pull/213)). On a server with a
  label service (`LABEL_SERVICE_URL`, off by default) a household that has
  saved its token under Settings → Label printer gets a 🏷️ button on every
  freezer batch and a "print a label" tickbox when freezing something. The
  label carries the dish name, shortened to fit, the date it was frozen and,
  for a batch from a meal or recipe, a QR code back to it through a short
  `/L/<code>` link. `GET /freezer` publishes `can_print_labels`;
  `POST /freezer/{id}/label` prints; `GET|PUT|DELETE /household/label-printer`
  manage the token, which is never returned, logged or exported. iOS build 35
  carries the same as a swipe action.

## 2026-09-30: the parser reads more of a recipe, and the plan shows its food

Released as **1.7.9**. No migrations, and nothing in the API changed shape.
Guidance changed, so this is **playbook v19**.

### Fixed

- **Ingest reads word amounts, pack sizes and compound imperial**
  ([#202](https://github.com/marco308/meals/pull/202), #188). "an egg" and
  "one onion" are 1 item, "a pinch of salt" is 1 pinch, "1 (400g) tin
  chickpeas" is 400 g, "2lb 4oz potatoes" is 1020 g and "2 x 5g sachets yeast"
  is 10 g. US pack sizes ("1 (14.5 ounce) can") parse too. Vague amounts ("a
  few", "a good pinch") keep the whole line as the name, as before.

- **Ingest keeps the amount on sticks, quarts and gallons** (#187). The parser
  read "2 sticks celery" as a count the API then refused, so the line was
  stored with no quantity; "2 sticks butter" now arrives as 226 g, and celery
  and cinnamon sticks as counts. "1 quart stock" was stored as one item of
  "quart stock" and is now 946 ml (a gallon is 3785 ml).

### Changed

- **`stick` is accepted as a natural unit, except for butter.** Loosened, not
  tightened: sticks of celery or cinnamon used to be refused. A stick of butter
  is still refused, with the 113 g conversion in the 422.
  The iPhone app's matching check (a stick is refused only when the food is
  butter) ships in its next build; builds already installed refuse every
  stick, which is stricter than the server and so never queues a drop.
- **The web app's plan shows the food**
  ([#210](https://github.com/marco308/meals/pull/210)). Each meal on the plan,
  and in the add-a-meal picker, has its first recipe photo where the emoji
  was, matching the Meals and Recipes pages. A meal with no photographed
  recipe keeps its emoji.

## 2026-09-28: iOS build 34, a Meals tab

Released as **1.7.8**. No migrations, and nothing in the API changed.
Announces iOS build 34 (`current_ios_build`).

### Added

- **iOS build 34 has a Meals tab.** The phone could browse recipes but not
  meals, which were only on screen while on the plan. The tab lists every
  meal with search, a slot filter, create, add-to-plan and delete, and
  Ingredients moves into Settings to keep the tab bar at five.

## 2026-09-28 — the plan reads in the order of the day

Released as **1.7.6**. No migrations, and nothing in the API changed shape.
Announces iOS build 31 (`current_ios_build`).

### Changed

- **The web app's plan is sectioned by slot**, as the iPhone app's always
  was: Breakfast, Lunch, Dinner, Snack, Other, with a meal that fills two
  slots under its own heading between them ("Breakfast or lunch") and a meal
  with no slot under Other. The slot chips on each row are gone, since the
  heading says it.

### Fixed

- **iOS build 31 puts the plan's sections in meal-of-the-day order.** Earlier
  builds sorted them alphabetically, so a plan read Breakfast, Dinner, Lunch.
  A test now reads the slot order back from the API, the web app and the
  iPhone app, since the three share no code.

## 2026-09-27 — a recipe's ingredients say what you think of them

Released as **1.7.5**. No migrations, and nothing in the API changed shape:
recipe lines already carried `is_staple`, `value_tier` and `value_note`.

### Added

- **The web app's recipe page shows each ingredient's staple flag and
  premium/budget verdict** as chips, with the household's "why" note beneath.
- **Clicking an ingredient on a recipe edits it in place**: aisle, staple,
  verdict and note, saved to the ingredient itself, so the change holds for
  every recipe, meal and list that uses it. Amounts stay in the recipe editor
  and renaming stays on Ingredients, where a rename that is really a merge is
  handled.

## 2026-09-27 — cooked meals sink

Released as **1.7.4**. No migrations, and nothing in the API changed shape.

### Changed

- **Cooked meals drop to the bottom of the plan.** A plan's `meals` come back
  with what is still to cook first, in the order it was added, then what has
  been cooked, most recent last; un-cooking one moves it back up. The server
  orders them, so the web app and every iPhone build already installed follow
  without an update.

## 2026-09-27 — meals fill more than one slot, show as cards, and stop multiplying

Released as **1.7.3**. One migration, additive only: `a1c5e9d3b7f2` adds
`meals.slots`, backfilled from `slot`. Guidance changed, so this is
**playbook v18**.

### Changed

- **The web app's Meals page is a grid of cards**, the same as Recipes. Each
  card's picture is up to four of the meal's recipe photos, laid out as in
  1.7.2's row tiles, and a meal with no photos shows its emoji there.

### Added

- **A meal can fill more than one slot.** `slots` on `POST`/`PATCH /meals`
  and in every meal read back, so an omelette can be breakfast *or* lunch.
  `slot` is kept and reads as the first of them; an older client re-sending the
  slot a meal already has leaves the others alone. `GET /meals?slot=` matches
  any of them. The web and iOS editors swap the one-slot field for toggles
  (breakfast, lunch, dinner, snack, other), and the MCP tools take `slots`.
- **`python -m app.merge_meals`** folds identical meals into the oldest of
  them (same name ignoring case, slots, recipes, scales and extras). Plan
  entries, cooked events and freezer batches move to the meal kept, and cooked
  counts are recomputed from the events. When two copies sit on one plan, the
  copy's entry goes, its cooking stays on the kept entry, and on the active
  plan its double share leaves the shopping list. Reports only unless given
  `--apply`.

### Fixed

- **Planning a recipe again no longer makes another meal.** The iPhone app's
  "Add to plan" on a recipe posts a new meal named after it every time, so a
  recipe planned five times became five identical meals in the library.
  `POST /meals` now returns the meal the household already has, with 200, when
  the one posted is an exact repeat: same name (ignoring case), slots, recipes
  and scales, and no loose ingredients. That fixes every build already
  installed, and assistants too, without an app update. A reuse is checked
  before the meals cap, since it adds nothing. Duplicates made before this
  are what `app.merge_meals` is for.

## 2026-09-27 — email verification, and meals show their food

Released as **1.7.2**. One migration, additive only: `c4e8a1f2d9b3` adds
`users.email_verified_at` and `households.reap_warned_at`, both nullable.

### Added

- **Email verification** (#122, Q26). On a server with SMTP, registering emails
  a code; `POST /auth/verify-email` redeems it and
  `POST /auth/verify-email/resend` sends a fresh one. Until then an account can
  do everything except invite people and fetch a recipe URL (403 saying how to
  confirm). `UserOut` gains `email_verification_pending`. Every existing account
  is backfilled as verified. Settings on the web has a card for the code.
- **A signup rate limit**: `SIGNUP_RATE_LIMIT_PER_HOUR` (5) new households per
  client address, answered 429. Registering with an invite is never counted.
- **Reaping households that never began**, after warning them:
  `python -m app.reaping` from cron, off unless `REAP_ABANDONED_AFTER_DAYS` is
  set. See Q26 for exactly what counts.
- **The web app's Meals list shows the food.** Each row's emoji is now a
  square tile of up to four of the meal's recipe photos (one fills it, two
  split it, three are one tall and two stacked, four are a 2×2). A meal with no
  photographed recipe keeps its emoji. Nothing changed in the API: meal
  recipes already carried `image_url`.

### Fixed

- **Ingredient parsing** ([#191](https://github.com/marco308/meals/pull/191)):
  mixed numbers ("1 1/2 tbsp") parse whole, a "2 x" line only takes a unit the
  parser knows, brackets are stripped before the comma split ("butter
  (unsalted, softened)"), and the protected-phrase fold is no longer cubic in
  a recipe's name lengths, which could hold the event loop for seconds.

## 2026-09-27 — the server announces iOS build 30

Released as **1.7.1**. No migrations, and nothing in the API changed shape.

### Changed

- **`current_ios_build` is 30**
  ([#184](https://github.com/marco308/meals/pull/184)), so `GET /client-config`
  tells older installs that a newer build exists. Build 30 is the one that sorts
  the shopping list by the store you're standing in
  ([#182](https://github.com/marco308/meals/issues/182)), matching against the
  store locations 1.7.0 added. It is on TestFlight; see
  [ios/CHANGELOG.md](ios/CHANGELOG.md). `min_ios_build` stays 0.

## 2026-09-27 — supermarkets know where they are

Released as **1.7.0**. **One migration** (`c4e7a2d91b30`), additive only: three
nullable columns on `supermarkets`, safe while the old task is still serving.
Nothing in the API changed shape except new optional fields.

### Added

- **A supermarket can say where the store is**
  ([#181](https://github.com/marco308/meals/issues/181), decision Q25).
  `latitude`, `longitude` and `radius_m` are optional on `POST` and
  `PATCH /supermarkets` and returned by `GET /supermarkets`. Latitude and
  longitude travel together (half a location is a 422 saying so), both null
  forgets the location, and `radius_m` defaults to 150 m (50 to 1000). It is the
  store's location, never a user's: the server has no field that could hold
  where a person is. The web app's Settings gains "Set to where I am now" and
  "Forget location" on each store, the household export carries the fields,
  and the MCP `list_supermarkets` marks a located store with 📍. `PRIVACY.md`
  says what is and isn't stored. This is what iOS build 30 matches against to
  sort the list by the store you're standing in
  ([#182](https://github.com/marco308/meals/issues/182)); against this release
  that build finally has something to match.

### Fixed

- **HTML entities no longer end up in ingredient names**
  ([#170](https://github.com/marco308/meals/issues/170)). Some sites escape the
  strings inside their JSON-LD, so `dijon mustard&nbsp;` was stored beside
  `dijon mustard`. Ingest decodes them in titles, steps, tags and ingredient
  lines, and every ingredient name is decoded before it is folded, so the two
  bad rows already in production now show up in
  `GET /ingredients/duplicates` and can be merged away.
- **`merge_ingredients` can rename a row listed as `unfolded`**
  (PR [#180](https://github.com/marco308/meals/pull/180)). The MCP tools looked
  every name up through the folded `name=` search, so the old spelling resolved
  to the keeper the tool had just created and the merge answered "Nothing to
  merge", leaving an empty row behind. A row stored under exactly the given
  name is now found first. MCP only; no API change.

## 2026-09-26 — ground cloves, goat's cheese and pea shoots keep their names

Released as **1.6.9**. No migrations, and nothing in the API changed shape.

### Fixed

- **"ground cloves" is no longer folded to "ground"**
  ([#165](https://github.com/marco308/meals/issues/165)). Stripping a form
  noun such as "cloves" left only its qualifier behind, so the spice was
  stored as an ingredient called "ground" and `GET /ingredients/duplicates`
  suggested it as the name to keep. A form noun now goes only when a food is
  left after it. "ground cloves" and "whole cloves" are in the aisle table as
  spices, so they also get 🌶️ instead of ❓.
- **Possessives keep their s**
  ([#168](https://github.com/marco308/meals/issues/168)). The singulariser
  took the s of "goat's" for a plural and stored "soft goat' cheese". A word
  ending 's is now left alone, a curly apostrophe folds to a straight one so
  both spellings share an ingredient, and a name the old rule mangled is
  reported under `unfolded` with its s restored, so tidying it is one merge.
- **Plural-only foods stay singular as modifiers**
  ([#169](https://github.com/marco308/meals/issues/169)). "pea shoots" was
  stored as "peas shoot" and "bean sprouts" as "beans sprout", because the
  plural of foods like peas, beans and noodles was restored on every word.
  Now only the head noun (the last word) keeps it: "pea shoot",
  "chickpea flour", "green beans". Names stored the old way are reported
  under `unfolded`, so tidying them is one merge.

## 2026-09-26 — heat grades kept in ingredient names

Released as **1.6.8**. No migrations, and nothing in the API changed shape.

### Fixed

- **"medium" is kept when it is a heat or strength grade**
  ([#167](https://github.com/marco308/meals/issues/167)). Ingredient-name
  folding stripped size words wherever they appeared, so "medium curry
  powder" merged into "curry powder" and `GET /ingredients/duplicates`
  suggested renaming "hot or medium chilli powder" to "hot or chilli powder".
  Size words now go only from the start of a name, and never from a food
  sold by grade (powders, pastes, sauces, salsa, curry, cheddar, sherry,
  oatmeal, noodles). Ingredients already folded are not split back apart.

## 2026-09-26 — undo the last tick, on the phone

Released as **1.6.7**. No migrations, and nothing in the API changed: the
upgrade nudge alone, released with iOS build 29.

### Changed

- **iOS 1.2 build 29** adds an undo button for the last tick on the
  shopping list, and is on TestFlight; `current_ios_build` moves to 29 so
  installs are told. Nothing in the API changed.

## 2026-09-26 — the offline shopping list, on the phone and on /privacy

Released as **1.6.6**. No migrations, and nothing in the API changed: the
`/privacy` wording and the upgrade nudge alone, released with iOS build 28.

### Changed

- **`/privacy` says what the app keeps through a sign-out.** The cached
  shopping list is cleared on sign-out, on account deletion and on moving
  household, as the page already claimed and build 27 did not do. Offline
  changes not yet sent are kept through a sign-out and sent only as the
  account and household that made them. The sign-in token is stored with the
  server that issued it and sent nowhere else. This describes iOS build 28,
  below, which fixes the offline shopping list and ships alongside it.
- **iOS 1.2 build 28** carries the offline shopping-list fixes
  ([#156](https://github.com/marco308/meals/pull/156)) and the password
  field for leaving a household of one
  ([#155](https://github.com/marco308/meals/pull/155)), and is on
  TestFlight; `current_ios_build` moves to 28 so installs are told.

## 2026-09-25 — codes spent once, addresses kept out of the logs

Released as **1.6.5**. One migration, `67a229a2837f`, which rebuilds
`household_invites` on SQLite and does nothing on Postgres.

Authentication hardening too, and one request changes shape for some
callers: `POST /auth/invites/redeem` needs the caller's password whenever it
would delete the household they are leaving (see **Changed**). The web app asks
for it now and the iPhone app from its next build; builds already installed get
a sentence saying what is missing.

### Security

- **`make up` no longer puts Postgres on the network.** The reference
  `docker-compose.yml` published the database's superuser, password `meals`,
  on port 5433 of every interface, and Docker's published ports go around ufw.
  It is now on `127.0.0.1:5433` for `make db`, and the password comes from
  `POSTGRES_PASSWORD`, whose default of `meals` is for laptops only.
- **Personal data stays out of the logs.** A failed email logged the
  recipient's address and the relay's reply, which quotes it again, and
  dunning logged the same reply as its reason. Both now log ids and the
  exception's class. A failed query no longer carries its bound values into
  the last-resort handler's traceback (`hide_parameters`), httpx no longer
  logs the full URL of every page an ingest fetches or every call the mounted
  MCP server makes, and aiosqlite no longer logs every statement's values
  under `LOG_LEVEL=DEBUG`.
- **Raw HTML in `/privacy`, `/support`, `/terms` and `/credits` is escaped.**
  The commonmark preset switches it on, whatever the comment said. The pages
  render exactly as before, since none of them used any.
- **A signature or bearer token with a non-ASCII byte in it is a 401, not a
  500.** `compare_digest` raises on such a string. On the billing webhook that
  500 was invisible to the alert and retried by the processor; the comparisons
  are over bytes now, so it is a counted `bad_signature`.
- **An invite code admits one person, even when several requests spend it at
  once.** Spending a code is now one conditional write, in the same transaction
  as the account or the move it pays for, so requests racing for a code get one
  success between them and the ordinary "not valid" answer otherwise. A refusal
  still leaves the code unspent. Password-reset codes are spent the same way.
- **Joining another household while you are the only member of yours asks for
  your password.** It deletes that household, as `DELETE /auth/me` does, and now
  asks for the same confirmation; `force` always comes with it. The endpoint is
  rate-limited like the other password checks. The move itself refuses to empty
  a household unless that confirmation was given, so other members leaving at
  the same moment can't bring it about either, and leaving never deletes
  anything, even then.
- **How long an answer takes no longer depends on whether the address has an
  account.** A failed login does the same bcrypt work either way, and
  `POST /auth/password-reset` answers before it looks the address up: the code,
  its row and the email all come after the response.
- **An API token can't create API tokens.** Only a signed-in session can, so
  revoking a token that leaked is enough.
- **An invite speaks for the lead who issued it.** Handing the lead on, leaving,
  being removed or deleting the account withdraws every code that member issued
  and nobody has used. Redeemed invites stay, as the record of who let whom in.
- **Changing a password retires outstanding reset codes**, as well as the
  sessions it already revoked.

### Fixed

- **Deleting an account on SQLite no longer deletes the invites it issued.**
  `f3a7c02e5b91` added the new `SET NULL` key beside the old `CASCADE` one
  instead of replacing it, so on SQLite both applied. `67a229a2837f` rebuilds
  the table with only the keys the model declares, and the suite now migrates
  a SQLite file and compares every foreign key with the models'.
- **A `%` in `DATABASE_URL` no longer stops the container booting.** Alembic
  handed the URL to ConfigParser, which read a percent-encoded password as
  interpolation and printed the whole URL, password included, on the way out.
- **A paused export no longer locks every write out on SQLite.** The export
  streams through an open cursor, which held SQLite's read lock for as long as
  the client took to download, so writes failed with "database is locked"
  after five seconds. SQLite now runs in WAL mode with a 15 second busy
  timeout.
- **The iOS targets stay failing when Xcode does.** `ios-testflight` deletes
  the last archive before it starts, so no failure has a stale build to
  upload, and `tests/unit/test_makefile.py` runs `ios-build`, `ios-test` and
  `ios-testflight` against stand-ins for Xcode's tools with whatever make the
  machine has (3.81 on a Mac, which ignores `.SHELLFLAGS`), so the fix in
  [#159](https://github.com/marco308/meals/pull/159) cannot quietly regress.
- **`.env` is kept out of the image's build context at every depth**, not just
  the root: `mcp/`, `skill/` and `web/` are copied in whole.
- **Coverage counts the lines after a database await**
  (`concurrency = ["greenlet", "thread"]`). `app/deps.py` read 79% covered
  when it was 96%.
- **bcrypt runs on a worker thread**, so sign-ins no longer hold up every other
  request in the process, `/healthz` included.
- **A new password over 72 bytes is a 422 that says so**, where it was a 500.
  The limit was counted in characters and bcrypt's is in bytes; accented
  letters and emoji take 2 to 4 each.
- **Display and household names are trimmed before they are measured**, so one
  made only of spaces is refused rather than stored empty.
- **An auth token row must say what kind it is.** `AuthToken.kind` no longer
  defaults to `session`, so a row written without one fails instead of becoming
  a credential.

### Changed

- `POST /auth/invites/redeem` takes an optional `password`, and answers 401
  without it when the caller is the only member of their household or sends
  `force`. That comes before the `force` 409, so an older client is told what
  is missing rather than asked to confirm something it then can't finish.
- Outgoing email gets `SMTP_TIMEOUT_SECONDS` (10 by default) for the whole
  send, where aiosmtplib allowed 60 seconds per command.

### Added

- **`FORWARDED_ALLOW_IPS` is documented** (README, "Behind a reverse proxy";
  `.env.example`; `SECURITY.md`) and passed through by `docker-compose.yml`.
  uvicorn reads it to decide whose `X-Forwarded-For` to believe, and behind a
  proxy the per-client auth rate limit depends on it.

### Notes for whoever deploys this

- A SQLite install switches to WAL on its first connection, after which
  `/data` holds `meals.db-wal` and `meals.db-shm` beside `meals.db`. Back up
  the directory rather than the one file, and keep it on a local disk: WAL
  does not work on a network filesystem.
- An existing compose stack keeps the password its volume was created with.
  Setting `POSTGRES_PASSWORD` later changes what the API and the backup
  sidecar send, not what Postgres expects, so run `ALTER ROLE meals PASSWORD
  '…'` first.

## 2026-09-25 — grant only what was paid for, bound what a request can cost

Released as **1.6.4**. **Two migrations**, both additive, run in this order:

- `ef71d71574d8`: four nullable columns on `households`, and a backfill
  naming the lead as the payer of every household that has paid (until now
  only the lead could open a checkout).
- `b9b700d074ec`: two columns on `list_item_sources` (`ad_hoc`, `meal_name`,
  both backfilled) and its `plan_meal_id` key moved from `ON DELETE CASCADE`
  to `SET NULL`. Checked on Postgres 17 and SQLite against rows written by
  1.6.3, down and up again on both, and on Postgres with 1.6.3 still serving
  against the migrated schema, as it does for the few seconds of a
  start-first rollout. Additive for clients too: no response field was
  removed or renamed, and the household export gains two.

Validation is tighter in a few places, each far past real use: a
non-finite quantity, `prep_minutes` or `cook_minutes` over 525,600, an
`aisle_order` longer than the 14 aisles, and an `X-Meals-Client` header whose
parts run past their bounds (which, like any unparseable one, makes an
unidentified client rather than a refusal).

The `/privacy` wording for the iOS offline-list fix
([#156](https://github.com/marco308/meals/pull/156)) is held back for the
build that ships it.

### Fixed

- **A declined renewal is no longer a year for free.** Stripe moves
  `current_period_end` on before it charges, and every subscription snapshot
  used to grant. A grant now needs `active` or `trialing` (and each processor's
  equivalent); `past_due`, `unpaid`, `incomplete` and `paused` hold the
  household to the moment the charge failed, so the grace period runs from
  there and a recovered card puts it back. An unknown status is refused rather
  than granted.
- **An entitlement follows one subscription, in order.** Grants and endings
  are matched to the subscription the household paid through and to the
  processor's own event time, so ending a second, accidental subscription no
  longer ends the first one's year, and a retry from before a cancellation no
  longer grants it back. A second subscription paying for a household already
  paid for is refused, which alerts. Processor events never change a comp that
  is in force.
- **Cancelling keeps the grace period TERMS promises.** A processor ending
  used to drop the household to free at once with no expiry, which skipped the
  14 days' grace and the lapse email. It now brings the expiry forward and keeps
  the tier, and a household whose subscription ended may pay again during its
  grace. `python -m app.entitlements revoke` is unchanged and still immediate.
- **Ignored events naming a household this server does not have** are
  recorded (the id in the text, not the foreign key) instead of failing the
  insert and answering an uncounted 500 that the processor retried until it gave
  up on the endpoint. An ending for a household that is not here is `ignored`
  rather than `orphan`, so a household deleting itself does not page anyone.
- **Two mappings that could never grant.** Paddle's `transaction.completed`
  and Lemon Squeezy's `subscription_payment_success` carry no subscription
  period, so every successful payment they reported was `refused` and alerted.
  Both are ignored now; the subscription's own update credits the year.
- **Lemon Squeezy's event name comes from the signed body.** The unsigned
  `X-Event-Name` header used to win over `meta.event_name`; now it may only
  agree with it, and a body without its own name is refused.
- **Billing belongs to the payer.** The webhook records whose card it is (the
  checkout now carries the member's id beside the household's), and
  `POST /billing/portal` opens a session for them alone rather than for whoever
  leads the household today. While it will renew, the payer may not hand on the
  lead, leave, be removed, redeem an invite elsewhere or delete their account:
  each answers 409 saying to cancel under Manage billing first.
- **The URL-ingest quota counts every ingest.** Two ingests at once could both
  read the same count and write the same number back; checking and charging is
  now one conditional `UPDATE`.
- **`/support` no longer links to a page this server doesn't have.** Its
  pointer to SECURITY.md was relative, so it worked on GitHub and 404'd on the
  served page, an App Store URL. It now points at the file on GitHub, and a
  test holds all four pages to links that work from either copy. The same
  paragraph no longer says the hosted server holds one household's data.
- **Editing a planned meal or recipe no longer gives its shopping-list lines
  new ids.** The re-sync deleted every line only that meal needed and made it
  again, so a tick the phone had queued offline against the old id came back
  404, and iOS drops a refused op (Q11): the tick was lost. It now updates the
  meal's share of each line in place and deletes a line only once nothing needs
  it. A line whose need changed comes back unticked and keeps "already have
  it", whether or not another meal shares it; before, that depended on whether
  the line happened to be rebuilt.
- **Editing a meal after "Finish shop" adds only the difference.** With the
  list archived and the plan still running, any edit put the meal's entire
  need back on the fresh list. What an archived list holds now counts as
  bought: 500 g to 600 g of mince adds 100 g, a new ingredient adds just
  itself, and swapping a recipe for one that uses the same onion doesn't add
  another onion.
- **Taking a meal off the plan no longer rewrites archived lists.** Its
  contributions were cascade-deleted from every list, archived ones included,
  so a finished shop's lines lost their quantities (visible in
  `GET /household/export`). On an archived list a contribution now keeps its
  quantity and the meal's name after its plan-meal goes, and an ad-hoc add is
  recorded as one rather than inferred from a missing plan-meal. The export
  gains `ad_hoc` and `meal_name` on each source.
- **Two recipes saved with `source_url: ""` stay two recipes.** The empty
  string was used as the parse-once cache key, so the second hand-typed recipe
  came back as the first, with a 200, and was thrown away; models send `""`
  through `submit_recipe` often. A blank `source_url` is now no URL, and
  `POST /recipes` strips it as `/recipes/ingest` always has.
- **`PATCH /recipes/{id}` with `"title": null` leaves the title alone** rather
  than answering 500. An explicit null still clears what may be empty (the
  photo, the method) and now leaves the title and tags alone, as the other
  PATCH endpoints do.
- **"New plan" on the web wraps up the plan it replaces.** It only created the
  new one, so the old plan stayed active out of sight and kept feeding the
  shopping list, every carried-over meal counted twice, while the toast said it
  had wrapped itself up. It now archives the current plan first, then starts
  the new one from it. The plan page lists any other active plan under **Also
  on the go**, and "Wrap up" no longer claims the list keeps the plan's items.
- **Recipe ingestion is bounded**
  ([#157](https://github.com/marco308/meals/pull/157)). Pages are requested
  uncompressed, and a server that compresses anyway has at most one layer of
  gzip or deflate undone here, under the 5 MB cap while it inflates. The whole
  fetch has one deadline (`RECIPE_FETCH_TIMEOUT_SECONDS` now covers DNS,
  redirects and the body together), no database connection waits on it, and
  the page is parsed in a worker thread with each ingredient line cut to the
  500 characters a line stores. Whatever a page holds ends as a recipe or the
  read-it-yourself 422: yields and times out of range are dropped, lines past
  100 are trimmed, and unreadable JSON-LD, an odd charset or a malformed URL no
  longer turns an ingest that was already charged into a 500. A URL stored by
  a concurrent request comes back as cached.
- **Non-finite quantities are refused**
  ([#160](https://github.com/marco308/meals/pull/160)). `Infinity`, `NaN` and
  amounts that overflow once converted are a 422 saying what to send instead.
  One already stored shows as no amount rather than failing every view of its
  list, and the export writes it as `null`.
- **A refusal can always be sent**
  ([#160](https://github.com/marco308/meals/pull/160),
  [#157](https://github.com/marco308/meals/pull/157)). A 422 that echoed
  `NaN`, `Infinity`, a body that isn't UTF-8 or half a surrogate pair went out
  as a 500.
- **Smaller** ([#157](https://github.com/marco308/meals/pull/157)): a
  supermarket's `aisle_order` is capped at the 14 aisles and checked for
  repeats in one pass; the `client_platform` and `method` labels on
  `meals_http_requests_total` are folded into fixed sets; an over-long
  `X-Meals-Client` build is an unidentified client rather than a 500; and
  `prep_minutes` and `cook_minutes` stop at a year.

### Added

- `payer_user_id` and `renews` on `GET /billing/subscription`, and an `unpaid`
  outcome on `meals_billing_webhooks_total`. `/privacy` says what else is now
  recorded and sent.

## 2026-09-21 — YAMP on the public pages

Released as **1.6.3**. No migrations, nothing in the API contract changed;
the web app and the served pages alone.

### Changed

- **The public pages say YAMP and describe the hosted service as it is**
  ([#153](https://github.com/marco308/meals/pull/153)). `/privacy`, `/support`,
  `/terms` and `/credits` are titled `<Heading> · YAMP` with the web app's
  favicon, and their text calls the product YAMP. The privacy, support and
  terms pages no longer say nothing is on sale and registration is closed:
  they name `meals.marcuslab.uk` as the hosted service, and the terms name
  Stripe Managed Payments as the merchant of record. The support page, an App
  Store URL, still names no price.

### Fixed

- **Ingredient rows fit a narrow card**
  ([#150](https://github.com/marco308/meals/pull/150), #146). With the sidebar
  open, the seven-column row folds onto two or three lines instead of spilling
  its buttons past the card.
- **Recipe tags collapse to the most used**
  ([#151](https://github.com/marco308/meals/pull/151)). The Recipes page shows
  the eight most-used tags and a "+N more" chip, rather than every keyword an
  ingested page ever brought along.

## 2026-09-21 — staples from the shopping list

Released as **1.6.2**. No migrations, nothing in the API contract changed;
the web app alone.

### Added

- **Staples can be added from the shopping list**
  ([#148](https://github.com/marco308/meals/pull/148)). Every line that is not
  already a staple gets a "staple" button that flags its ingredient, so it
  moves into the staples check. The staples check gains an "Add staple" box
  and a "not a staple" undo on each row. Because the check only shows staples
  with a line on the current list, adding one there also gives it a hidden,
  quantity-less line unless the list already carries it.

## 2026-09-03 — hide what's in the trolley

Released as **1.6.1**. No migrations, nothing in the API contract changed;
the web app alone.

### Added

- **The shopping list can hide what is already ticked**
  ([#142](https://github.com/marco308/meals/pull/142)). By the end of a shop
  most of the list is struck through and the rows still worth walking to are
  buried among them; a "Hide ticked" toggle in the page head walks the list
  down to what is left. The rows stay in the DOM and only CSS hides them, so
  the tallies stay honest, the optimistic tick still hides a row before the
  server answers, and one click brings everything back for a mis-tick. An aisle
  whose every line is done goes with its rows, a fully ticked list says so
  rather than looking empty, and the toggle flips in place — no refetch, no
  lost scroll position halfway down an aisle. The "already have it" pile is
  left alone.

## 2026-09-03 — what the webhook was throwing away

Released as **1.6.0**. **One migration** (`b9d33848e592`), additive: one
nullable column on `households`.

Both fixes came out of putting a real Stripe sandbox payment through the
deployment. The grant itself was right — signature verified, one ledger row,
tier and expiry correct, caps flipped — and then two columns were empty, because
the parser read the billing period and dropped the rest of the object.

### Fixed

- **The founding price snapshot is what the processor reported**
  ([#128](https://github.com/marco308/meals/issues/128)). 1.4.1 started writing
  `BILLING_PRICE_PENCE` on the first grant; the webhook now prefers the price
  carried by the event itself, because the setting is what this server *offers*
  and the snapshot is what this household *agreed*, and the two diverge the day
  the price changes. It is the *list* price, not the invoice total, so tax added
  by the merchant of record for one country does not make two founding prices
  differ. The setting remains the fallback for an event that names no price
  (Lemon Squeezy's does not), and nothing is written once a snapshot exists.
- **A renewal at a higher price renews.** Handing `grant` a differing price used
  to be an error, which is right for an operator typing one and wrong for a
  processor reporting this year's list price: it would have answered
  `outcome=refused`, which means somebody paid and was not credited. The two
  callers now say which they are.
- **"Manage billing" opens the household's own portal**
  ([#129](https://github.com/marco308/meals/issues/129)) via a minted session,
  rather than linking Stripe's no-code login page — which asks somebody who is
  already signed in for their email address and then emails them a link. The
  webhook now keeps the processor's customer id, which it had all along.
  `BILLING_MANAGE_URL` stays as the fallback for comps, older rows and the two
  processors that hand out per-subscription URLs instead.
- **The manage link no longer renders for households that never paid.** A link
  to a login page they have no account on is not a feature.

### Added

- `POST /billing/portal` and `can_manage` on `GET /billing/subscription`.

## 2026-09-03 — the freezer

Released as **1.5.0**. One additive migration, `a6c2e9f14b37` (a new
`freezer_items` table; nothing existing changes).

### Added

- **Freezer stock** (decision Q24, PR [#139](https://github.com/marco308/meals/pull/139)).
  A running tab of cooked portions waiting to be eaten, kept as one row per
  **batch** — a label, the portions left, the date it went in, a note — rather
  than a merged count per dish, because two batches of chilli a month apart are
  two things to eat oldest-first. A batch is named one way: a meal (it takes
  the meal's name), a recipe (the title), or free text for food that never came
  through the plan. The meal and recipe links are `SET NULL`, so tidying the
  library never empties a freezer. `GET /freezer` lists oldest first with a
  portion total; `POST /freezer` adds a batch, never merges; `POST
  /freezer/{id}/take` eats from one and deletes it at zero; `PATCH` recounts or
  renames; `DELETE` bins it. It touches neither the plan nor the shopping list.
- **The web app has a Freezer page** — the list oldest-first with a "been in a
  while" flag past 90 days, minus-one and plus-one, remove with confirmation,
  and an add dialog with meal, recipe and free-text tabs.
- **Three MCP tools** — `get_freezer`, `add_to_freezer` (resolves a name
  against meals, then recipes, and falls back to free text; `as_text` forces
  it) and `take_from_freezer` (oldest batch first, spilling into the next). The
  skill and prompt pack gain a freezer section, so this is **playbook v17**.
- **`freezer_items` joins the limits vocabulary**, counted in batches (hosted
  100 / 1,000 / 2,000; unlimited by default like everything else), and the
  household export gains a `freezer` section.
- **iOS 1.2 build 27** carries the freezer screen off the Plan tab and is on
  TestFlight; `current_ios_build` moves to 27 so installs are told.

### Fixed

- **Web: the `hidden` attribute now actually hides a form field.** `label.field
  { display: block }` was beating the browser's `[hidden]` rule, so anything
  toggled with `el.hidden` stayed on screen.

## 2026-08-24 — record the price, absorb the races

Released as **1.4.1**. No migrations.

### Fixed

- **A payment now records what was agreed.** `households.price_pence` was
  written by nothing that ships: the webhook granted without it and the
  operator command has no flag for it, so every household that actually paid
  had an empty price snapshot. §6's "founding price for life" is a promise
  stored on the row, `/privacy` says the server records "what it agreed to
  pay", the ops listing has a column for it and the web app has a sentence for
  it, and all four were describing a column nothing filled in. A grant now
  writes `BILLING_PRICE_PENCE` the first time a household pays, and
  deliberately never again: sending today's price on a renewal would make
  `entitlements.grant` refuse the renewal of anybody who bought before a rise,
  which is the promise failing in the most expensive direction.
- **Two deliveries of one webhook that overlap are a duplicate, not a 500.**
  Processors send duplicates and retry on any non-2xx, so both copies can pass
  the ledger check before either writes, and the second was answered with an
  unhandled `IntegrityError`. No second year was ever granted — the ledger's
  uniqueness is what refused it — but the response asked for a retry that would
  fail identically, and the outcome reached no counter, which is exactly the
  silent billing failure that module exists to not have. It now reads that
  refusal as the duplicate it is, and re-raises anything that is not the
  ledger's uniqueness.
- **A double-tapped "Create household" answers 409 rather than 500.**
  `POST /auth/register` checks the address and then inserts, so two overlapping
  registrations for one email raced to the unique index and the loser got an
  unhandled error instead of the sentence pointing at `POST /auth/login`.
  Nothing was left behind either way (the rollback takes the half-made
  household with it, which is why the instance ceilings are checked before any
  of it), and that is now covered by a test.

## 2026-08-24 — say what this is built on

Released as **1.4.0**. No migrations.

### Added

- **`/credits`**, served by every deployment from
  [CREDITS.md](CREDITS.md) on the same rails as `/privacy`, `/support` and
  `/terms`: what the server is built on, under which licences, with a note on
  each of the fifteen dependencies this project actually chose. Neither client
  ships third-party code, and the page says so rather than letting anyone
  assume otherwise. Nothing obliges it (the wheels carry their own licence
  files into the image, which is what MIT, BSD and Apache-2.0 ask of a
  distribution) beyond it being the decent thing to do.
- `backend/tests/unit/test_credits.py` resolves both `uv.lock` files down to
  what installs on Linux and fails when a shipped package is uncredited, when a
  credited one no longer ships, or when a row names no licence. A credits page
  nobody lints is a credits page that quietly stops being true.
- **An About card in the web app's Settings**, which is the first link anywhere
  in the web client to `/privacy`, `/support`, `/terms` and `/credits`. Linted
  against the pages router, so a fifth page fails CI until somebody decides
  where it belongs.
- **A Credits link in the iPhone app's Settings**, following the connected
  server like the privacy and support links do. Still no link to `/terms` from
  iOS, deliberately: that is the page with the price on it, and 3.1.3(f) is
  what the listing rests on. A lint in the Python suite keeps it that way,
  since there is no iOS job in CI.

## 2026-08-23 — pin the version that decides who is selling

Released as **1.3.1**. No migrations.

### Fixed

- **The Stripe API version is pinned on the checkout request** rather than
  inherited from the account's default. `managed_payments[enabled]` — the
  parameter that makes Stripe the merchant of record, and the whole reason §7
  chose one — exists only from `2025-03-31.basil`. An account on an older
  default would have rejected it and failed every checkout, and the setting that
  decides it is one this server cannot see. Found while setting up a sandbox:
  Stripe's own integration snippet sends the header and this code did not.

## 2026-08-23 — the web half of it

Released as **1.3.0** and deployed to `meals.marcuslab.uk` the same evening.
**No migrations**, so the rollout was an image swap.

Nothing here is switched on for that deployment either. It sets no
`LIMITS_PROFILE` and no `BILLING_API_KEY`, so the usage panel, the signup table
and the subscription card are all absent, `POST /billing/checkout` does not
exist, and `billing_enabled` is false. What changes for a user of it is one
button: their household's data, in one file, from Settings.

The web half of the money, and the web half of the limits. Two issues, both of
them the same shape: the freemium machinery existed and nothing a household
could see used it.

### Added

- **The web app shows a household what it is allowed**
  ([#120](https://github.com/marco308/meals/issues/120)). Settings gains a
  usage panel from `GET /limits`, the signup screen lists what an account here
  includes from the unauthenticated `GET /client-config`, and there is finally a
  button for `GET /household/export`, which had worked since #97 and been
  reachable only by somebody who knew the API existed. `limited` is the switch:
  on a server that has configured nothing, none of it appears.
- **A checkout can be started** ([#121](https://github.com/marco308/meals/issues/121)).
  `POST /billing/checkout` opens a hosted checkout with the household id where
  the webhook will look for it, and `GET /billing/subscription` says what a
  household has, until when, where it came from and where to manage it. Stripe,
  Paddle and Lemon Squeezy, as before. Web only: the iPhone app carries no price,
  no button and no link to one (`planning/08-freemium.md` §6).
- **`GET /client-config` publishes `billing_enabled`**, the single answer to
  whether this server sells anything at all — a different question from whether
  it limits anything, and one a client would otherwise have to infer from a 404.
- **`PRIVACY.md` names the processor**, which that section promised to do before
  any money moved: Stripe Managed Payments for the author's hosted service, with
  what is sent to them when a checkout starts (an email address and a household
  id, and nothing else).

### Notes for whoever deploys this

- **Still inert.** `BILLING_API_KEY` and `BILLING_PRICE_ID` are unset here, so
  `POST /billing/checkout` does not exist, and `billing_enabled` is false.
- **A server that sells must set `DEFAULT_HOUSEHOLD_TIER=free`** and it now
  refuses to boot otherwise: households starting on the top tier already have
  everything a subscription would buy, so every checkout would be refused with a
  409 that reads like a bug rather than a setting.
- No migrations.

## 2026-08-23 — the freemium backend, end to end

Deployed to `meals.marcuslab.uk` as **1.2.0**. **Two migrations**
(`74e2494dfabf`, `508d35134cdc`), both additive: five nullable columns on
`households` and one new `billing_events` table. Safe under the start-first
rollout, since neither takes anything away from the outgoing container still
reading those tables.

**Nothing in this release is switched on here.** The family instance sets no
`LIMITS_PROFILE`, no `MAX_HOUSEHOLDS`, no `BILLING_PROCESSOR` and no entitlement
on any household, so every limit is unlimited, the instance ceilings are
absent, `/billing/webhook` does not exist, and no household has an expiry to
lapse past. What actually changes for a user of this deployment is two new
endpoints that answer honestly about having no limits, and a `/terms` page that
says almost none of it applies to them. That is the whole point of §1: the
freemium machinery is invisible on a server that sells nothing, and this deploy
is the first real test of that claim against a live household.

This closes issues #95 through #100, which is the whole of
`planning/08-freemium.md` §8.

### Added

- **The billing webhook** ([#99](https://github.com/marco308/meals/issues/99)),
  and it **ships inert**: with `BILLING_PROCESSOR` unset the route does not
  exist at all (404, the posture `/metrics` takes without a token), because a
  self-hosted instance has no billing and must not be able to acquire one by
  accident. **One migration**, a new `billing_events` table.
- **Stripe Managed Payments, Paddle and Lemon Squeezy are all supported**,
  selected by `BILLING_PROCESSOR`. The requirement is a merchant of record, so
  that EU B2C digital-services VAT is the seller's to file rather than ours;
  that is not the same as "not Stripe", since **Managed Payments is Stripe
  acting as merchant of record** and runs on an existing Stripe account.
  Ordinary Stripe leaves the tax with you and is deliberately not what
  `stripe` means here. All three formats were read from the live
  documentation: Paddle signs `"{ts}:{body}"`, Lemon Squeezy signs the raw
  body, Stripe signs `"{ts}.{body}"`. Stripe's is the one a hand-rolled
  verifier gets wrong — several `v1` signatures can be live at once while an
  endpoint secret rolls, and the `v0` scheme it sends beside test events must
  be ignored rather than accepted.
- **No webhook can grant an entitlement with no end date.** A grant without an
  expiry never lapses, so it would quietly hand out a subscription nobody has
  to renew; an event carrying no billing period is refused and recorded
  instead.
- **A retry cannot grant a second year.** Every event is recorded once in a
  ledger keyed on `(processor, event_id)`; Lemon Squeezy sends no event id, so
  its key is a digest of the body, which makes an identical retry land on the
  same row. Processors retry on any non-2xx, so a blip between granting and
  answering 200 is the expected case rather than a rare one.
- **Nothing fails quietly**, which is the point of the whole design: every
  request ends as exactly one counted, logged, recorded outcome, including the
  ones that decide to do nothing. Deterministic failures — a duplicate, an event
  naming no household, one the entitlement layer refused — answer 200 so the
  processor stops retrying something that will fail identically, and are counted
  for the alert instead. Only genuinely transient failures 500 and are retried.
  Alert on `increase(meals_billing_webhooks_total{outcome=~"orphan|refused|bad_signature|unsigned|stale|unreadable"}[1h]) > 0`.
- A cancellation is deliberately **not** a revocation: Lemon Squeezy's
  `subscription_cancelled` starts a grace period that runs to the paid-through
  date, and cutting the entitlement short there would take away days somebody
  paid for. The entitlement expires on its own.

### Changed

- **The Apple review account is comped to the paid tier**
  ([#100](https://github.com/marco308/meals/issues/100),
  `planning/08-freemium.md` §6). `python -m app.provision` now puts the
  household it makes on a permanent comp through `services/entitlements.grant`,
  on creation and on every re-run, because an aged-out resubmission is exactly
  when a lapsed entitlement would bite. A reviewer who meets a cap sees broken
  functionality and files a 2.1 rejection rather than reading the reasoning. No
  expiry (a dated comp is a rejection scheduled for whenever it passes) and no
  price (nothing was paid, and a written price would make a later real purchase
  refuse itself). On a server with no limits it is a column nothing reads.
- **The App Store description no longer says "no subscription."** Not because
  it was a call to action, but because it stops being true the day the hosted
  tier opens, and a description contradicting the operator's own terms page is
  worse than a missing selling point. The replacement says the parts that stay
  true: the app is free, the software is free and open source, and you can run
  it yourself. A unit test now lints the fenced blocks that actually ship, since
  there is no iOS job in CI to catch it.
- **Guideline 3.1.3 re-read and recorded** (`planning/08-freemium.md` §6). The
  case is now numbered **3.1.3(f)** and names web hosting outright. The
  external-link rules did loosen, but only for the **United States storefront**;
  one binary and one set of metadata ship worldwide, so the strictest storefront
  sets the rule and the conservative wording stands unchanged.

### Added

- **Tests pinning that a cap can never become a wall.** `CommerceFreeTests`
  in the iOS suite asserts that 402, 403 and 503 arrive as ordinary
  `.server(status:detail:)` errors shown verbatim, and that **only** a 426 can
  put the app behind `UpgradeRequiredView`, with the 426 case as the control so
  the check cannot pass vacuously. This is also the answer to "what do the
  builds already in the wild do with a 402": the same thing, because nothing
  special-cases them and nothing ever did.

- **Entitlements: one row says what a household is on and until when**
  ([#99](https://github.com/marco308/meals/issues/99),
  `planning/08-freemium.md` §2 and §5). Beside the existing `tier` and price
  snapshot, a household now carries `paid_until`, where the entitlement came
  from, and a one-line note. **One migration**, every column nullable.
- **Lapsing is derived, never written back.** Past its expiry plus
  `ENTITLEMENT_GRACE_DAYS` (14), a household reads as `free` through
  `limits.effective_tier`, which is the only reader. Nothing rewrites `tier`,
  so nothing is deleted, everything already there stays readable, the plan
  stays usable, the shopping list keeps working, the export stays free, and a
  renewal is one column rather than a reconstruction. **A null `paid_until`
  never lapses**, which is every self-hosted household.
- **Comp tooling from day one**: `python -m app.entitlements` comps, extends,
  revokes and lists who is paid, ordered with whatever needs attention first.
  An operator command on the box, like `app/provision.py`, because a
  spreadsheet is not a source of truth. Extending an active year adds to its
  end so renewing early costs nothing; extending a lapsed one starts from
  today so nobody pays for the weeks they were locked out of growing.
- **The founding price is defended, not just stored.** §6 promises it for life,
  so `grant` refuses to overwrite an existing price and says why. Revoking
  keeps it, so coming back costs what it always did.
- **Dunning**: `python -m app.dunning` from cron sends one email before expiry
  and one after, through the SMTP password reset already uses. Each is marked
  once so there is never a third, both marks are cleared when the expiry moves
  so next year gets its own pair, and a relay failure marks nothing so the next
  run retries rather than swallowing somebody's only warning. A server with no
  SMTP does nothing and says so.

### Not included

- **The billing webhook**, deliberately. #99 says to choose a merchant of
  record before writing it and §7 has not: signature verification, event names
  and payload shape are all processor-specific, so writing it now would be
  guessing. Everything above is processor-independent and is what the webhook
  will call when there is one.

- **`/terms`, a terms and refunds page**
  ([#98](https://github.com/marco308/meals/issues/98)), shipped exactly the way
  `/privacy` and `/support` are: a markdown file COPYed into the image,
  rendered by `routers/pages.py`, exempt from the client gate, curled by CI
  against the built image, and advertised on the JSON landing at `/`.
- **It is written to be true on a server that sells nothing**, which is every
  server today. It opens by saying that almost none of it applies to a
  self-hosted instance, where the AGPL is the whole agreement, and it states
  plainly that nothing is on sale yet and nobody has been charged. What it
  commits to when that changes: £20 a year per household, a full no-questions
  refund inside 30 days, best effort rather than an SLA from a one-person
  operation, tested nightly backups, 90 days' notice and a pro-rata refund if
  the service ever ends, and nothing deleted on cancellation ever.
- **A billing section in `PRIVACY.md`**, because `/privacy` is a live App Store
  URL that promises this project holds no payment details. It now says so
  explicitly: no payment is taken anywhere today, and when it is, it goes
  through a third-party merchant of record whose name will appear there before
  the first charge, with card details never reaching this server or its author.

- **`GET /household/export` returns everything a household owns in one request**
  ([#97](https://github.com/marco308/meals/issues/97)) — recipes with their
  lines, the ingredient library, meals, plans, the cooked history, saved
  supermarkets and every shopping list including the archived ones, as one JSON
  document. Ids are kept so it is importable in principle; every reference
  carries the name beside the id so it is readable in practice, without joining
  anything.
- **It is free on every tier and always will be** (`planning/08-freemium.md`
  §1). Nothing in `app/limits.py` touches it: "take your data and go self-host"
  being one request is what makes hosting somebody's data defensible, and it is
  the same answer whether or not anyone is paying. It is equally useful with no
  hosting business at all — the thing to run before a migration, and the
  per-household complement to the whole-database `backup/` sidecar.
- **Streamed row by row**, so a 2,000-recipe household starts arriving
  immediately instead of being assembled in memory. Deterministic ordering
  throughout, so two exports of an unchanged household are the same bytes and
  can be diffed.
- **Credentials and bookkeeping stay behind**: no password hashes, API tokens
  or invite codes, and none of this server's own record *about* the household
  (its tier, any price, the ingest counter), which means nothing on the box it
  is moving to. The field lists are explicit rather than reflected off the
  table, and a test fails when a new column is neither exported nor written
  down as deliberately excluded.
- Import is **not** included, on purpose: id collisions, ingredient folding and
  unit canonicalisation make it a bigger design question, and it should not have
  held the export up.

- **`MAX_HOUSEHOLDS` and `MAX_USERS` bound the instance, not the household**
  ([#96](https://github.com/marco308/meals/issues/96),
  `planning/08-freemium.md` §3). The per-household caps say what one family
  costs and nothing about how many families the box can hold; these are that
  number, and the founding-cohort cap from `planning/06-marketing.md` §1b is now
  a setting rather than a note in a document. Unset by default, so a self-hosted
  server behaves exactly as it did.
- **A full server answers 503 with a waitlist sentence** rather than accepting
  somebody it has no room for. 503 and not 402/403 on purpose: no tier lifts
  this, the caller has done nothing wrong, and a waitlist means "later, yes",
  which is the one thing a status code can carry that 403 cannot. Being full
  stops new registrations and nothing else — everyone already here keeps
  writing, logging in and shopping.
- **The refusal depends on who is knocking.** A stranger starting a household of
  their own is offered the waitlist. Somebody registering against an invite is
  expected — a household here issued them a code — so they are told their code
  is unspent and still good once room appears, which it is: the check runs
  before anything is written, so a refusal consumes no invite and leaves no
  half-made household. `POST /auth/invites/redeem` is never refused by either
  ceiling, because moving an existing user between existing households adds no
  account and can only *lower* the household count.
- **Both ceilings ride on `/metrics`** as `meals_households_limit` and
  `meals_users_limit`, beside the counts they bound, so "nearly full" is a
  dashboard line rather than something learned from the first person turned
  away. Unset reports `+Inf` rather than 0, which would read as "this server
  allows no households" and make the ratio a division by zero.
- `REGISTRATION_ENABLED=false` is untouched and keeps its own 403: that server
  is closed rather than full, so the answer there is still an invite code.
- **`GET /limits` publishes what a household is allowed** and how much of it is
  left — every resource with its limit, usage and remainder, plus the tier the
  numbers came from ([#95](https://github.com/marco308/meals/issues/95),
  `planning/08-freemium.md` §4). An assistant about to import two hundred
  recipes can now ask before it starts rather than stopping on the fifty-first,
  which is worth more than any refusal sentence. The endpoint holds no numbers
  of its own: everything comes from the module that would refuse the write, so
  what is published and what is enforced cannot drift apart. `limit` is the
  number the household will actually meet, whichever of its tier's cap and the
  server's fair-use ceiling is lower, and `upgradable` carries the same
  judgement that picks 402 from 403.
- **It answers on a server that limits nothing**, reporting every resource as
  unlimited rather than 404ing, so no client has to special-case its absence —
  and it counts nothing there, because an unlimited allowance has nothing to be
  short of. The module's "no queries when nothing is configured" promise holds
  on the endpoint as well as on the write path.
- **`check_limits` MCP tool** and a golden rule in the skill and prompt pack
  telling an assistant to check before a bulk import, which is the only time
  ordinary use comes near a limit.
- **`free_tier_limits` on `GET /client-config`**, unauthenticated, so a signup
  page can show what an account costs nothing before anybody has one to log in
  with. Every value is null on a server that caps nothing, which says
  "unlimited" and names no hosted tier that does not exist. Additive, so older
  clients ignore it.

## 2026-08-22 — backups that recover on their own

Deployed to `meals.marcuslab.uk` as **1.1.1**, by digest and verified: the live
API reports 1.1.1, the rollout converged before that was checked, and each
service runs the digest the deploy asked for. **No migration.** The running
backup container was checked for the fix itself rather than just a new digest,
and reports healthy.

### Fixed

- **The backup sidecar can recover from a missed night again.** One failed run
  used to stop backups indefinitely: `freshness.sh` (which is the HEALTHCHECK)
  fails at 36h, swarm then kills the container roughly every 25 minutes, but
  `BACKUP_ON_START=auto` only took a dump when *no* dump existed at all. A
  stale-but-present dump therefore sent every restart straight back to sleeping
  until the scheduled time, which it was always killed long before reaching.
  One missed night on 2026-08-20 cost three days with no backup while the
  service looked merely restarty. `BACKUP_ON_START=auto` now asks
  `freshness.sh` instead of asking whether a file exists, so the check that
  kills the container is the same one that decides to dump on start, and a kill
  becomes the recovery rather than the trap.
- **A wedged backup can no longer stop the nightly loop.** `pg_dump` ran with no
  timeout of any kind, so a database that accepts a connection but never answers
  left it blocked forever: no dump, no `.part` file, and no event line, which is
  exactly what the 2026-08-20 miss looked like. `PGCONNECT_TIMEOUT` (15s) bounds
  getting a connection and `DUMP_TIMEOUT_S` (1h) bounds the dump itself, both
  failing loudly so `outcome=error` reaches the staleness alert. `RUN_TIMEOUT_S`
  (2h) is a backstop around the whole run, so a hang nobody predicted still
  leaves the loop running. Partial dumps are now cleaned up on failure instead
  of accumulating. Where `timeout` is unavailable the scripts run unbounded
  rather than not at all, since depending on a missing command would recreate
  the very bug these guard against.

## 2026-08-22 — hosted tier limits

Deployed to `meals.marcuslab.uk` as **1.1.0**. **One migration**,
`b1d73e5c9a24`, applied on rollout: six additive columns on `households`, and
both existing households backfilled to `tier = 'unlimited'`. No `LIMITS_*` is
set on this deployment, so nothing about it is capped and nothing behaves
differently — which is the promise the feature is built on, checked rather than
assumed.

### Added

- **Per-household limits, and every one of them defaults to unlimited** (issue
  [#94](https://github.com/marco308/meals/issues/94), `planning/08-freemium.md`).
  `app/limits.py` holds one `Limits` set of numbers per tier and one
  `enforce()` the service layer calls immediately before a row is inserted. A
  server that sets nothing has no caps, no paywall, and nothing anywhere that
  says a hosted tier exists — `enforce()` returns before it runs a single query,
  which is both the promise and the implementation of it. `LIMITS_PROFILE=hosted`
  runs the published table, `LIMITS_OVERRIDES` tunes any single number as JSON,
  and `DEFAULT_HOUSEHOLD_TIER` decides what a new registration starts on.
  Members, recipes, ingredients, meals, lines per meal, plans, meals per plan,
  supermarkets, API tokens and monthly URL ingests all have a boundary; every
  one is a plain `COUNT` with no locking, because two concurrent creates
  overshooting by one is cheaper to tolerate than to prevent.
- **Two refusals, because a caller has to act differently.** A tier cap a bigger
  tier would lift answers **402** and says so only in the status code; the
  sentence stays factual and points nowhere, so it reads the same on a
  self-hosted box and the iPhone app can render it verbatim without becoming a
  shop. A fair-use ceiling — or a cap the largest tier cannot lift — answers
  **403** and says that no tier goes further. Both name the limit, the tier and
  the number in use, and end with something to do instead, because an assistant
  bulk-importing will meet these and that sentence is the whole of what it can
  act on. Every block logs `limit.reached`; `outcome="ceiling"` on a paid
  household is the one worth alerting on.
- `households.tier`, plus the price snapshot the founding-price-for-life promise
  needs (`price_pence`, `price_currency`, `price_set_at`) and the URL-ingest
  counter (`ingest_period_started_at`, `ingests_used`). The ingest quota is the
  one limit that cannot be a `COUNT`: counting rows would refund it every time a
  recipe was deleted, which is exactly the loop it exists to stop. It is charged
  up front and committed before the page is fetched — the bandwidth is spent
  whether or not the page turns out to be readable — and `POST
  /recipes/{id}/reparse` costs the same allowance as `POST /recipes/ingest`,
  since it makes the same outbound request. A household whose library is already
  full is refused before either, so a full library never costs a fetch.
- **Archived plans do not count against the plans cap.** There is no way to
  delete a plan — its cooked history is the reason — so counting them would have
  made that cap a wall nothing could bring a household back under: the twentieth
  week planned and never another, with the iPhone app's "add to plan" dead
  behind it. Finishing a week is what frees the place for the next one.
- **Loo roll, toilet paper and water find their aisles**, and two guards keep
  the new "water" keyword honest: water chestnuts stay in tins and rose water
  stays with the baking. Keywords only — the aisle vocabulary the skill
  publishes is unchanged, so no client needs to know.
- **`integrations/node-red/`**: a worked example that drains an Alexa shopping
  list into the household's via `POST /shopping-list/items`. It talks to the
  public API and ships nothing into the image.

### Unchanged on purpose

- **`/shopping-list*` is exempt from every limit, in every tier**, exactly as it
  is exempt from the client gate. iOS drains its offline queue through those
  endpoints and drops any op the server refuses (Q11), so a cap there would
  delete what somebody typed in a supermarket rather than reduce their features.
  That is why an ad-hoc add can still create an ingredient after the ingredient
  allowance is spent, and why items-per-list and archived-shops carry no
  enforcement at all.
- PATs, `/mcp`, `/skill` and `/prompt-pack` are never gated by a tier. Being over
  a limit blocks only the writes that *grow* a household: nothing is deleted,
  nobody is ejected, and everything already there stays readable and usable.

## 2026-08-18 — household admin

Deployed to `meals.marcuslab.uk`. **One migration**, `a2f61d38c095`, applied on
rollout and backfilled: the existing household took its earliest user as lead.

### Added

- **A household knows who is in it, and you can leave one** (issue
  [#52](https://github.com/marco308/meals/issues/52), decision Q23).
  `GET /auth/household` returns the household with every member — name, email,
  when they joined and who admitted them — and `PATCH /auth/household` renames
  it or hands the lead to someone else. `DELETE /auth/household/members/{id}`
  removes a member, or leaves the household when the id is your own: the two are
  one endpoint because they are one act, moving a person into an empty household
  of their own. Nobody is deleted by it — account, password and every session
  and API token survive, and the recipes, plans and history stay with the
  household they always belonged to.
- **`POST /auth/invites/redeem`, so leaving isn't a one-way door.** An invite
  code could only ever be spent at registration, which meant a member who left
  had a working account and no way into any other household short of deleting
  it and signing up again. Redeeming while signed in changes which household the
  account reads and nothing else. It is also the only one of these that can
  destroy anything: leaving is refused when you are the last member, so it can
  never vacate a household, while redeeming out of a household of one that still
  holds recipes needs `{"force": true}` — the same idiom as a forced re-parse. A
  household nobody ever put anything in doesn't ask.
- **A lead**: `households.lead_user_id`, the member the household is billed to.
  Set to whoever registered it, backfilled on existing households to their
  earliest user, and passed to the longest-standing member automatically if a
  lead deletes their account. A lead who wants to leave hands over first. The
  iOS register screen can finally name the household it creates, which the API
  has accepted since Q19 and no client ever sent.

### Changed

- **Only the lead can invite or remove people** (Q23), which amends Q19's "no
  roles inside a household". Everything about the food stays equal — every
  member still adds, edits and deletes any recipe, plan or list — because the
  reason for the lead is billing and nothing else: hosted YAMP is priced per
  household, so the household needs one unambiguous answer to whose card it is.
  Reading `GET /auth/invites` and `GET /auth/household` stays open to everyone;
  who could walk into your house is not the lead's private business.
- `POST /auth/invites` and `DELETE /auth/invites/{id}` are therefore **the first
  non-additive change this API has made**. A non-lead on iOS build 16 or later
  still sees "Invite someone" and now gets a 403 — legibly, as the sentence the
  app prints under the button, naming the lead to ask. `MIN_IOS_BUILD` stays at
  `0`: a readable refusal is not worth cutting off every install below the next
  build.

### Migration

One column, `households.lead_user_id`, backfilled in the same revision
(`a2f61d38c095`). Verified on SQLite and Postgres, up and back down.

## 2026-08-17 (later the same day) — portions, re-parse, un-cook

Deployed to `meals.marcuslab.uk`. No migration: every one of these lands on
columns that already existed, which is why four features could go out together.

### Added

- **Un-cook** (issue [#51](https://github.com/marco308/meals/issues/51)).
  `DELETE /plans/{plan_id}/meals/{plan_meal_id}/cooked` takes back a mis-tap on
  the same path that recorded it, and `times_cooked` stops being a one-way
  ratchet on the counter that answers "what do we actually eat". `cooked_events`
  is otherwise append-only and deleting is still the right move here: the rows
  say "we ate this", a mis-tap means we didn't, and a compensating row would
  leave the history asserting both. Counters are recomputed from the events
  rather than decremented, so deleting this plan-meal's rows and re-deriving is
  the whole correction. The undo reads its meal and recipes off the **events**,
  not off the meal as it stands now, so a meal edited since cooking brings down
  the recipe actually cooked and leaves one added afterwards at zero.
- **Re-parse a recipe from its source page** (issue
  [#54](https://github.com/marco308/meals/issues/54)).
  `POST /recipes/{recipe_id}/reparse` is the deliberate exception to parse once,
  reuse forever (Q3): never automatic, only ever asked for. It updates in place,
  because the recipe's id is what meals and their shopping-list contributions
  point at, and re-parsing into a new row would strand every one of them. The
  id, the `source_url` cache key, the cooked history and the household's
  ingredient curation all survive; title, servings, times, image, instructions,
  tags and ingredients are replaced, and the active list re-syncs to them. A
  recipe marked `edited` is a 409 explaining what would be lost, overridable
  only with `{"force": true}`, which then clears the flag, since the stored
  recipe is the page again rather than someone's correction. Nothing is written
  unless the parse succeeds, so a dead page, or one that has lost its JSON-LD,
  leaves the recipe exactly as it was.
- **Cooking for a number of people** (issue
  [#53](https://github.com/marco308/meals/issues/53)). A meal's recipe line now
  takes `servings` as an alternative to `scale`; the server divides by the
  recipe's own figure and stores the same multiple it always stored, so the
  shopping list, the meal resync and the cooked history are untouched. The
  readback is **`scaled_servings`**, not `servings`: that name already means the
  recipe's own figure, and redefining it in place is exactly the meaning change
  the client contract forbids. Sending both for one recipe is a 422, as is
  asking for portions of a recipe that never said how many it serves, because
  guessing a serving count would silently change how much food someone buys.
- Two MCP tools, `undo_meal_cooked` and `reparse_recipe`, taking the server from
  27 to **29**. Both are there because "no, not that one" and "the page has been
  fixed since" are things people say in conversation rather than in a UI.

### Changed

- **Ingestion caps how much of a page it will read** (issue
  [#55](https://github.com/marco308/meals/issues/55)). `fetch_page` read the
  whole body into memory with only the fetch timeout bounding it, and the URL is
  the caller's, so a pathological page was a memory spike on the database's own
  machine: the last unbounded input on a path that already validates public
  addresses and pins redirects. The read now streams and stops at
  `recipe_fetch_max_bytes` (5 MB, overridable like the timeout beside it). A
  declared `Content-Length` over the ceiling is refused before a byte is read,
  but that is a courtesy rather than the guard, since the header is the remote
  server's own claim; the running total is what actually holds. Redirect hops
  stream too, so their bodies are abandoned rather than read in full on the way
  past. Streaming rules out `response.text`, which needs the whole body
  buffered, so the decode is now explicit: the charset the response declared
  else UTF-8, with undecodable bytes replaced rather than fatal, because a page
  with a few bad bytes can still carry perfectly good JSON-LD.
- The skill and prompt pack teach portions and re-parse, and retire the "there
  is no un-cook" line they had been telling assistants (playbook v13 to v15).

The iOS halves are on TestFlight rather than in this deploy: portions and
fractional scales in build 24, un-cook in build 25, both on the new 1.1 train.
Per-build detail is in [ios/CHANGELOG.md](ios/CHANGELOG.md).

## 2026-08-17 — nightly backups, live

Deployed to `meals.marcuslab.uk`. No migration, and no API change: this is a
new sidecar next to the database, plus the procedure for getting the data back.

### Added

- **The stack backs itself up.** [`backup/`](backup/) is a container that takes
  a nightly `pg_dump -Fc`, reads each dump back with `pg_restore --list` before
  it counts as one, keeps 7 daily and 4 weekly (the first dump of each ISO week,
  hard-linked so it costs no disk until the daily copy expires), and optionally
  uploads a gpg AES-256 encrypted copy anywhere rclone can reach. It is in
  [`docker-compose.yml`](docker-compose.yml), so a self-hosted stack is covered
  from the first `make up`. Closes
  [#9](https://github.com/marco308/meals/issues/9).
- **A restore script that has been rehearsed**, not just written:
  `restore.sh latest` restores into a scratch database and prints what came
  back. CI runs a dump-and-restore against seeded data on every push, and the
  drill was performed against production on 2026-08-17 — dump, restore, boot an
  API against the result, read the shopping list and cooked history back
  through the API. Steps and numbers in [`backup/README.md`](backup/README.md).
- **Noticing when it stops.** The container reports unhealthy once the newest
  dump passes 36h, and every run writes one event line in the same shape as the
  API's event log (`logger=meals.backup`, `outcome=ok|error`, and a `stage` when
  it failed). The deployment alerts on the absence of a successful one.

## 2026-08-13 (later the same day) — observability, metrics, MCP SDK 2.0

Deployed to `meals.marcuslab.uk`. No migration. Verified across the rollout by
polling `/healthz` through Traefik every 200ms: **1401/1401 requests 200**, no
failures, which is the `start-first` + `lbswarm=true` pair still holding.

### Added

- **Structured logging and request observability**, with no new dependencies.
  JSON lines in production and readable text for `make run` and tests
  (`LOG_FORMAT` / `LOG_LEVEL`). One access line per request carrying the matched
  route *template*, duration, the `X-Meals-Client` fields and — once
  authenticated — user and household ids; healthy `/healthz` polls stay quiet
  so the 5s container healthcheck doesn't drown the log. Every response now
  carries `X-Request-ID`, and an unhandled exception logs its traceback and
  answers with a 500 quoting that id, which is the difference between "a
  reviewer got an error" and the diagnosis in
  [ios/CHANGELOG.md](ios/CHANGELOG.md#the-21a-rejection).
- **Named domain events** via `log_event()`: registrations, invites, deletions,
  failed logins, rate-limit trips, client-gate rejections, and the recipe
  ingest funnel including the `ai_parsed` step that closes the 422 loop. Ids
  and enums only — never emails, tokens or full URLs, matching what `/privacy`
  promises.
- **`GET /metrics`**, Prometheus format, guarded by `METRICS_TOKEN`: unset (the
  default, and what a self-hoster gets) it 404s and the refresh task never
  starts. Request counters and latency histograms are labelled by route
  template with everything unmatched collapsed to `unmatched`, so a scanner
  probing random paths can't mint timeseries. `log_event()` also increments
  `meals_events_total{event, outcome}`, making every named event graphable
  without extra instrumentation. Process, platform and GC collectors ride
  along, plus whole-server usage gauges (households, users, recipes) refreshed
  once a minute by a lifespan task.

### Changed

- **The MCP server is ported to SDK 2.0.** `FastMCP` became `MCPServer`, the
  `settings.host` / `port` / `stateless_http` / `transport_security` knobs
  became per-app keyword arguments, and the `request_ctx` contextvar is gone —
  a handler only sees the request context if it declares a `Context` parameter.
  That last one is the one that mattered: http mode exists to forward the
  calling client's own `Authorization` header (Q15), and every tool reaches the
  API through helpers several frames below the handler. Rather than thread a
  `Context` through all 27 tools and their lookup helpers for no behaviour
  change, a server middleware publishes the request's headers in a contextvar
  of our own for the life of the request. Verified on the deployment: a full
  streamable-HTTP session (initialize, initialized, `tools/list`) returns all
  **27 tools**.

## 2026-08-13 — password reset, live

Deployed to `meals.marcuslab.uk`. No migration.

### Added

- `GET /client-config` now publishes `password_reset_enabled`, so a client can
  tell whether the server it is pointed at can send email at all rather than
  offering a "Forgot password?" link that always 503s. Self-hosted servers
  without SMTP are the normal case, not the broken one.

### Changed

- **Password reset works on the deployment.** `SMTP_*` is configured against
  Resend on the verified `marcuslab.uk` domain, so `POST /auth/password-reset`
  emails a code instead of returning 503. Closes
  [#7](https://github.com/marco308/meals/issues/7).

## 2026-08-06 — the web app, policy pages, and the 2.1(a) fix

Deployed to `meals.marcuslab.uk`. No migration. This is the deploy that App
Review's second look landed on, and the one that carried everything merged
since 25 July.

### Added

- **A web app**, served by the API itself at `/app` (`web/` in the repo) — the
  big-screen client. Same-origin with the endpoints it calls, no build step, no
  external requests; covers the plan, the shopping list (staples check,
  "already have it", finish-the-shop, previous shops), recipe library with URL
  ingest, meals, the ingredient catalogue (aisles, staples, value verdicts,
  duplicate merge), and settings (invites, API tokens, password, account
  deletion). Browsers at `/` on a deployment with no `marketing_url` configured
  now land there instead of `/docs`; the JSON landing advertises it as `app`.
  Assets are served `Cache-Control: no-cache` so a deploy shows up on the next
  page load.
- `GET /privacy` and `GET /support` — the App Store requires publicly reachable
  policy and support URLs, and the deployment is the only thing this project
  already hosts. Unauthenticated, exempt from the client gate, and rendered
  from `PRIVACY.md` / `SUPPORT.md` in the repo so the published page can't
  drift from the one GitHub shows.
- An in-app invite flow (Settings → Invite someone). `POST /auth/invites` has
  existed since Q19 but only through the API, which left "get your partner onto
  your server" as a curl command.
- App Store submission material under `ios/AppStore/`: listing copy, App Review
  notes, the App Privacy questionnaire answers, and a submission checklist.
- `make ios-screenshots` — boots a simulator against a locally seeded API and
  captures the App Store screenshot set through a UI test, so the shots can be
  regenerated instead of re-staged by hand.
- `python -m app.provision` — creates one account, in a **new and empty
  household**, on a server whose registration is closed. Written for the Apple
  Review account: a reviewer has to be able to sign in and use the app, and must
  not see a real household's data while doing it. An invite would have done the
  opposite.
- `app.seed` now honours `SEED_EMAIL` / `SEED_PASSWORD`, so the demo content can
  fill an account that already exists rather than only creating its own. When
  credentials are supplied it prints no password and mints no API token: that
  path is for real servers, and the first run against one put a live password
  in a terminal and left a token that had to be revoked. CodeQL caught the
  password half of it.
- CI now checks `/privacy` and `/support` against the built image. They render
  markdown that is COPYed into the image separately from `app/`, so forgetting
  them is a live App Store listing pointing at a 404.
- **Per-store aisle orders** (`/supermarkets`). A household can save a walking
  order per shop and pick the active one in settings; that order drives the
  shopping-list sort and `GET /aisles`, which is how iOS learns a new order
  without an app update. The emoji vocabulary itself stays central. An order
  saved before an aisle existed gains it at the end, so adding an aisle can
  never invalidate a saved supermarket.
- **❄️ Chilled**, walking between meat & fish and dairy: houmous, fresh dips
  and fresh pasta had no shelf and fell to ❓, or worse, mis-filed under dry
  goods on the bare "pasta" keyword. A data migration re-files ❓ rows with
  those exact names and never touches a tag a person set.
- **Ingredient rename** in both clients. A name is the identity key (every
  write finds-or-creates by its folded form, Q21), so this resolves what the
  typed name folds to rather than PATCHing the column: same row, existing row
  (a merge, which asks first), or a free name (created carrying this row's
  aisle, staple flag and verdict). References follow in every case, so recipes,
  meals and old shops never dangle. No API change; both clients orchestrate the
  lookup, POST and merge the skill already teaches.
- Sorting the ingredient catalogue by aisle or by value verdict, not just name.

### Changed

- **The duplicates dialog lets you pick the keeper** instead of fixing one per
  group: every spelling gets a radio with the suggested keeper pre-selected,
  per-row curation shown, and a warning when the pick isn't the canonical name
  (new writes would quietly recreate the row you just merged away). Each
  catalogue row also gains a manual "merge…" picker for the pairs the finder
  deliberately won't claim (Q21).
- 🥛 is now plain **Dairy**, not "Dairy & eggs". UK stores don't chill eggs.
- The staples check shows only staples, which is what it says on the button.
- The iOS app now defaults to `https://meals.marcuslab.uk` rather than
  `http://localhost:8000`. A public download that opens on a dead localhost URL
  looks broken; the field is still editable, which is the whole point of a
  self-hosted client.
- The login screen says what the server field is for and that self-hosting is
  the supported route, instead of presenting an unexplained URL box.
- Account settings (password, sign-out, deletion) moved out of the Plan tab's
  overflow menu into a Settings tab. App Review expects account deletion to be
  findable, and buried in a plan menu it was findable by neither them nor a user.
- iOS marketing version 0.1 → **1.0**, build 15 → **23** over the course of
  this window, and `current_ios_build` with it. A build can only attach to an
  App Store version record whose version string it matches, which makes every
  0.1 build TestFlight-only forever. Per-build detail is in
  [ios/CHANGELOG.md](ios/CHANGELOG.md); **1.0 carrying build 23 was approved
  2026-08-12** and is on the App Store.
- **Privacy policy** (13 Aug 2026): disclosed that the developer reads the
  aggregated, opt-in usage statistics and crash reports Apple provides through
  App Store Connect and Xcode. Nothing changed in the app: it still ships no
  analytics, crash-reporting or third-party code, and the App Store privacy
  questionnaire answers are unchanged. The policy previously implied the
  developer saw nothing at all, which would have stopped being true the moment
  those free Apple dashboards were opened.

### Fixed

- **The stale-connection 500 that got 1.0 rejected under guideline 2.1(a).**
  The engine was built with no `pool_pre_ping` and no `pool_recycle`, so the
  pool kept Postgres connections the swarm's overlay network had already
  dropped as idle, and the first request after a quiet spell got one. On a
  low-traffic server that is a real category of user, and one morning it was
  App Review. `/healthz` touches no database, so the healthcheck gating the
  zero-downtime rollout stayed green through four of these in 24 hours.
  Postgres only: recycling in-memory SQLite would discard the tests' schema.
  Full diagnosis at
  [ios/CHANGELOG.md](ios/CHANGELOG.md#the-21a-rejection).
- **A successful sign-in no longer spends the brute-force budget.** The other
  half of the same incident: the reviewer's retries after the 500 hit
  `auth_rate_limit_per_minute`, so they locked themselves out of their own
  account purely by trying again. Brute force is a stream of failures, so a
  success now refunds its attempt. Per-IP keying would not have helped, since
  one person retrying ten times exhausts their own bucket however precisely
  you identify them.
- **The app claimed to support iPad.** `TARGETED_DEVICE_FAMILY: "1"` was set at
  the project level in `ios/Meals/project.yml`, but xcodegen writes `"1,2"`
  onto every iOS target and a target setting beats a project one — so every
  build up to and including 16 shipped `UIDeviceFamily = [1, 2]` for a UI never
  designed or tested on an iPad. It surfaced as App Store Connect refusing the
  submission until 13" iPad screenshots were supplied, and it is also why
  validation used to insist on the `~ipad` orientation keys. Build 17 is the
  first that is really iPhone-only.

## 2026-07-25 — multi-household tenancy, account lifecycle

Deployed to `meals.marcuslab.uk`. Migration `d9e4b17c3a86`; the existing
account kept its household, and nothing was migrated between households.

### Added

- **Multiple households on one server** (decision Q19). `POST /auth/register`
  now creates a new, empty household; joining an existing one requires a
  single-use code from `POST /auth/invites`. `household_id` scoping was already
  enforced on every query, which is what made this a small change.
- **Password reset** (Q20): `POST /auth/password-reset` emails a typeable code,
  `POST /auth/password/reset-confirm` redeems it. Reset codes live in
  `auth_tokens` under `kind="reset"` and are barred from authenticating by the
  `deps.AUTHENTICATING_KINDS` allow-list.
- **Account deletion** (Q20): `DELETE /auth/me`. Deleting the last member of a
  household deletes that household's data; deleting anyone else deletes only
  them.
- **Remote MCP with per-caller auth**: streamable HTTP at `/mcp`, forwarding
  each request's own bearer token to the API. The MCP server holds no
  credentials of its own in http mode.
- **Client version gate** (`app/client_gate.py`): `GET /client-config`
  publishes `min_ios_build` and `current_ios_build`; builds below the floor get
  a 426. `/shopping-list*` is permanently exempt so a blocked app can still
  drain its offline queue.
- **Premium vs budget ingredient verdicts** (Q17), a 🧼 Toiletries aisle, recipe
  photos, recipe editing, per-meal scaling, and offline reads for plan and
  recipe views.
- CI (`.github/workflows/ci.yml`): lint, tests, Alembic against real Postgres,
  and a `docker compose` boot with an endpoint smoke test.

### Fixed

- Two Alembic heads that took the API down, plus a test that fails if it
  happens again.
- Orphaned plan rows when a meal was deleted.

### Security

- `REGISTRATION_ENABLED=false` set on the deployment. Invite codes are still
  honoured, so a closed server can still admit the people it chose.
- Relicensed AGPL-3.0 with an `ios/` carve-out for App Store distribution.

## 2026-07-24 — first deployment

`https://meals.marcuslab.uk` went live: swarm stack behind Traefik, Postgres
17, Cloudflare-resolved TLS. Moved to the `zaphod` worker node on 2026-07-25.

### Added

- The whole of F1–F4 and F6: recipe ingestion from schema.org JSON-LD, the
  recipe library, meal-options plans (pools, never calendars), the
  provenance-tracked aisle-sorted shopping list, per-user auth with PATs, the
  MCP server, and the published skill and prompt pack.
- Native SwiftUI iOS app with the offline-first shopping list (decision Q11),
  proven end to end with the API stopped.
