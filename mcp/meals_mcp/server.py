"""Meals MCP server — task-level tools over the Meals REST API (layer 2 of
the BYO-AI strategy). Any MCP-capable assistant gets the meal-planning
workflow out of the box; the REST API remains the universal floor.

Two modes (decision Q15 / issue #6):
    stdio (default)  each user runs their own process; MEALS_API_TOKEN in the
                     env authenticates every call
    http             the shared remote endpoint (streamable HTTP, deployed
                     behind Traefik at /mcp); the server holds no token —
                     each request must carry the caller's own
                     "Authorization: Bearer <token>" header, forwarded to the
                     API untouched, so every client acts as themselves

Config (env):
    MEALS_API_URL        base URL of the backend (default http://localhost:8000;
                         the deployed stack points at the api container)
    MEALS_API_TOKEN      stdio mode only: a personal API token from POST /auth/tokens
    MEALS_MCP_TRANSPORT  stdio (default) or http
    MEALS_MCP_HOST/PORT  http mode bind address (default 0.0.0.0:8000)
    MEALS_MCP_OAUTH      http mode: set to 1 wherever the API has OAUTH_ENABLED
                         (decision Q27), and /mcp answers a request without a
                         valid token with a 401 pointing at the API's OAuth
                         metadata, which is how a claude.ai connector learns to
                         sign in. Still no credential of its own: the token is
                         checked by asking the API who it belongs to.
"""

import os
import uuid
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp.server import MCPServer, ServerRequestContext
from mcp.server.auth.provider import AccessToken, TokenVerifier
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

# Mirrors the <!-- playbook-version: N --> stamp in skill/SKILL.md (a test fails if
# they drift, and the backend suite fails if the guidance changes without a bump).
# Instructions ship fresh on every connection, so this is the one channel that can
# tell an assistant its installed skill snapshot has gone stale.
PLAYBOOK_VERSION = 27

# The caller's HTTP headers for the request being served, or None over stdio
# (and in direct tool-function calls), where env-token auth applies.
#
# The SDK used to expose the live request through a contextvar of its own
# (mcp.server.lowlevel.server.request_ctx, read via FastMCP.get_context());
# since SDK 2.0 a handler only sees the request context if it declares a
# Context parameter, which every tool and every helper below would have to
# thread through. _capture_caller_headers puts it back in one place, and the
# contextvar is now ours rather than an SDK internal that can move again.
_caller_headers_var: ContextVar[Mapping[str, str] | None] = ContextVar("meals_caller_headers", default=None)


async def _capture_caller_headers(
    context: ServerRequestContext[Any, Any],
    call_next: Callable[[ServerRequestContext[Any, Any]], Awaitable[Any]],
) -> Any:
    """Server middleware: publish this request's headers for the duration of
    the handler. `context.request` is the Starlette request over streamable
    HTTP and None over stdio."""
    token = _caller_headers_var.set(getattr(context.request, "headers", None))
    try:
        return await call_next(context)
    finally:
        _caller_headers_var.reset(token)


mcp = MCPServer(
    "meals",
    middleware=[_capture_caller_headers],
    instructions=(
        f"Meal planning and shopping tools. Playbook v{PLAYBOOK_VERSION} is current: if "
        "an installed meal-planner skill or prompt pack states a lower version, it is "
        "stale — re-fetch /skill or /prompt-pack from this deployment and tell the user. "
        "Quantities must be metric (g/kg/ml/l), a spoon (tsp/tbsp, sent as written) or a "
        "count of a natural unit ('2 tins', '3 cloves') — convert anything else before writing. The shopping list is aisle-sorted and "
        "knows which meal needs every item."
    ),
)


class ApiError(Exception):
    """Raised with the backend's rich error text so the assistant can act on it."""


def _caller_headers() -> Mapping[str, str] | None:
    """The connecting client's HTTP headers when serving streamable HTTP; None
    over stdio (and in direct tool-function calls), where env-token auth
    applies."""
    return _caller_headers_var.get()


#: Set by `http_app()`: this process serves the remote endpoint. From then on
#: a call that reaches `_client()` without a caller's headers is refused rather
#: than fall back to MEALS_API_TOKEN, so "no fallback in http mode" holds even
#: if the SDK one day stops running the middleware for some request (#261).
_serving_http = False


def _client() -> httpx.AsyncClient:
    caller_headers = _caller_headers()
    if caller_headers is not None:
        # Remote mode: act as the connecting user. Forward their bearer header
        # verbatim and never fall back to a server-side token — a baked-in
        # token would make every client act as that token's owner.
        auth = caller_headers.get("authorization")
        headers = {"Authorization": auth} if auth else {}
    elif _serving_http:
        raise ApiError(
            "this remote MCP server holds no credentials of its own and this request carried none: connect with "
            "an 'Authorization: Bearer <token>' header (a personal API token from POST /auth/tokens)"
        )
    else:
        token = os.environ.get("MEALS_API_TOKEN", "")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.AsyncClient(
        base_url=os.environ.get("MEALS_API_URL", "http://localhost:8000"),
        headers=headers,
        timeout=30,
    )


async def _call(method: str, path: str, **kwargs: Any) -> Any:
    async with _client() as client:
        response = await client.request(method, path, **kwargs)
    if response.status_code == 401:
        if _caller_headers() is not None:
            raise ApiError(
                "authentication failed: connect to this MCP server with an "
                "'Authorization: Bearer <token>' header — create a personal API "
                "token with POST /auth/tokens after logging in"
            )
        raise ApiError(
            "authentication failed: set MEALS_API_TOKEN to a personal API token "
            "(create one with POST /auth/tokens after logging in)"
        )
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise ApiError(f"API error {response.status_code}: {detail}")
    if response.status_code == 204:
        return None
    return response.json()


def _fmt_qty(item: dict) -> str:
    display = item.get("display") or ""
    return f" — {display}" if display else ""


def _fmt_cooked(entity: dict) -> str:
    """'cooked 3×' — the answer to 'what do we actually eat' (issue #13)."""
    count = entity.get("times_cooked") or 0
    if not count:
        return ", never cooked"
    last = (entity.get("last_cooked_at") or "")[:10]
    return f", cooked {count}×" + (f" (last {last})" if last else "")


def _fmt_value(item: dict) -> str:
    """Premium/budget buying advice, rendered where the choice is made."""
    tier = item.get("value_tier") or "any"
    badge = {"premium": "⭐ worth paying up for", "budget": "💷 own-brand is fine"}.get(tier, "")
    bits = [bit for bit in (badge, item.get("value_note")) if bit]
    return f"  [{' — '.join(bits)}]" if bits else ""


def _fmt_recipe_summary(recipe: dict) -> str:
    time_bits = []
    if recipe.get("prep_minutes"):
        time_bits.append(f"prep {recipe['prep_minutes']}m")
    if recipe.get("cook_minutes"):
        time_bits.append(f"cook {recipe['cook_minutes']}m")
    times = f" ({', '.join(time_bits)})" if time_bits else ""
    servings = f", serves {recipe['servings']}" if recipe.get("servings") else ""
    return f"{recipe['title']}{times}{servings}{_fmt_cooked(recipe)} [id: {recipe['id']}]"


# ------------------------------------------------------- names into records
#
# Every tool that takes a name goes through here (#320). The rule: an id wins,
# then an exact name (case and spacing aside), then part of a name if only one
# thing has it. A blank name and an ambiguous one are refused before anything
# is written, because acting on the first match deleted the wrong meal and
# said nothing. The API returns these lists whole, so one match is one match.


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _matching(
    query: str,
    records: list[dict],
    what: str,
    *,
    name: Callable[[dict], str],
    ids: Callable[[dict], list[str | None]],
    missing: str,
    partial: bool,
) -> list[dict]:
    wanted = _fold(query)
    if not wanted:
        raise ApiError(f"Say which {what}: the name was blank, so nothing was changed.")
    matches = [r for r in records if wanted in ids(r)]
    matches = matches or [r for r in records if _fold(name(r)) == wanted]
    if partial:
        matches = matches or [r for r in records if wanted in _fold(name(r))]
    if not matches:
        raise ApiError(missing)
    return matches


def _ambiguous(query: str, matches: list[dict], what: str, describe: Callable[[dict], str], pass_next: str) -> ApiError:
    options = "; ".join(describe(r) for r in matches)
    return ApiError(
        f"'{query}' matches more than one {what}: {options}. Nothing was changed. "
        f"Call again with {pass_next}, and ask the user which if it isn't clear."
    )


def _own_id(record: dict) -> list[str | None]:
    return [record.get("id")]


def _pick(
    query: str,
    records: list[dict],
    what: str,
    *,
    name: Callable[[dict], str],
    describe: Callable[[dict], str],
    missing: str,
    ids: Callable[[dict], list[str | None]] = _own_id,
    partial: bool = True,
) -> dict:
    """The one record `query` means, or an ApiError saying what to pass instead."""
    matches = _matching(query, records, what, name=name, ids=ids, missing=missing, partial=partial)
    if len(matches) > 1:
        shared = len({_fold(name(r)) for r in matches}) < len(matches)
        pass_next = "the id of the one you mean (some share a name)" if shared else "the full name of the one you mean"
        raise _ambiguous(query, matches, what, describe, pass_next)
    return matches[0]


def _pick_all_named(
    query: str,
    records: list[dict],
    what: str,
    *,
    name: Callable[[dict], str],
    describe: Callable[[dict], str],
    missing: str,
    ids: Callable[[dict], list[str | None]] = _own_id,
) -> list[dict]:
    """Every record of the one name `query` means, in the order given: two
    batches of chilli are one food, chicken stock and chicken curry are not."""
    matches = _matching(query, records, what, name=name, ids=ids, missing=missing, partial=True)
    if len({_fold(name(r)) for r in matches}) > 1:
        raise _ambiguous(query, matches, what, describe, "the full name of the one you mean")
    return matches


def _fmt_meal_option(meal: dict) -> str:
    """A candidate, with what is in it: that tells two "Chilli"s apart."""
    parts = [r["title"] for r in meal["recipes"]] + [line["name"] for line in meal["loose_ingredients"]]
    contents = f": {', '.join(parts)}" if parts else ""
    return f"{meal['name']} ({_slots_label(meal)}{_fmt_cooked(meal)}){contents} [id: {meal['id']}]"


async def _find_meal(name: str) -> dict:
    """Resolve a meal by name or id across the whole library: a meal worth
    editing isn't necessarily on the current plan."""
    meals = await _call("GET", "/meals")
    known = ", ".join(m["name"] for m in meals) or "(no meals yet)"
    return _pick(
        name,
        meals,
        "meal",
        name=lambda m: m["name"],
        describe=_fmt_meal_option,
        missing=f"No meal matching '{name}'. Meals: {known}",
    )


async def _resolve_recipes(terms: list[str]) -> list[dict]:
    """Accept recipe ids or titles — an assistant saying 'add garlic bread'
    shouldn't have to look the id up first."""
    if not terms:
        return []
    library = await _call("GET", "/recipes")
    known = ", ".join(r["title"] for r in library) or "(library is empty)"
    return [
        _pick(
            term,
            library,
            "recipe",
            name=lambda r: r["title"],
            describe=_fmt_recipe_summary,
            missing=f"No recipe matching '{term}'. Library: {known}",
        )
        for term in terms
    ]


def _recipe_in_meal(term: str, recipes: list[dict], meal: dict, otherwise: str) -> dict:
    """A recipe named among the ones a meal has, not the whole library: "the
    curry" in a meal with one curry is that one, however many exist."""
    known = ", ".join(r["title"] for r in recipes) or "(no recipes)"
    return _pick(
        term,
        recipes,
        f"recipe in '{meal['name']}'",
        name=lambda r: r["title"],
        describe=lambda r: f"{r['title']} [id: {r['id']}]",
        missing=f"'{term}' isn't in '{meal['name']}', so nothing was changed. Recipes in it: {known}.{otherwise}",
    )


# ---------------------------------------------------------------- recipes


@mcp.tool()
async def ingest_recipe(url: str) -> str:
    """Add a recipe from a URL. Cached recipes return instantly; new pages are
    parsed from their JSON-LD. Only public http(s) pages are fetched — a URL on
    a private network is refused. If the page has no structured data, or the
    site blocks the server's fetch, this tool tells you to read the page
    yourself and call submit_recipe instead."""
    try:
        result = await _call("POST", "/recipes/ingest", json={"url": url})
    except ApiError as exc:
        return str(exc)
    recipe = result["recipe"]
    status = "already in the library (cached)" if result["cached"] else "parsed and saved"
    lines = "\n".join(f"  - {line['name']}{_fmt_qty(line)}" for line in recipe["ingredients"])
    return f"Recipe {status}: {_fmt_recipe_summary(recipe)}\nIngredients:\n{lines}"


@mcp.tool()
async def reparse_recipe(recipe: str, force: bool = False) -> str:
    """Re-read a recipe from the page it came from, when the source has been
    corrected. Recipes are parsed once and reused forever, so this is the only
    way to pick up a change — and it is never automatic.

    The recipe keeps its id, its cooked history and its place in any meal, and
    the shopping list follows the new ingredients. A recipe the household has
    edited is refused unless force=True, because re-parsing would replace those
    corrections with whatever the page says now: ask before forcing it."""
    try:
        found = (await _resolve_recipes([recipe]))[0]
        fresh = await _call("POST", f"/recipes/{found['id']}/reparse", json={"force": force})
    except ApiError as exc:
        return str(exc)
    lines = "\n".join(f"  - {line['name']}{_fmt_qty(line)}" for line in fresh["ingredients"])
    return f"Re-parsed from the source page: {_fmt_recipe_summary(fresh)}\nIngredients now:\n{lines}"


def _fmt_steps(recipe: dict) -> str:
    source = "written by an assistant" if recipe.get("steps_source") == "ai" else "matched by name"
    note = " (an assistant's steps exist for an older version)" if recipe.get("steps_outdated") else ""
    rows = []
    for step in recipe.get("steps", []):
        uses = ", ".join(f"{i['name']} {i['amount']}" if i.get("amount") else i["name"] for i in step["ingredients"])
        section = f"[{step['section']}] " if step.get("section") else ""
        rows.append(f"  {step['number']}. {section}{step['text']}" + (f"\n     uses: {uses}" if uses else ""))
    return f"Cook-mode steps, {source}{note}:\n" + ("\n".join(rows) or "  (no method written down)")


@mcp.tool()
async def get_cook_steps(recipe: str) -> str:
    """Show a recipe's cook-mode steps and everything annotate_recipe_steps
    needs to rewrite them: the method, each ingredient line with its
    ingredient_id and amount, and the steps_fingerprint to quote back."""
    try:
        found = (await _resolve_recipes([recipe]))[0]
        full = await _call("GET", f"/recipes/{found['id']}")
    except ApiError as exc:
        return str(exc)
    lines = "\n".join(
        f"  - {line['name']} ({line['display'] or 'no amount'}) ingredient_id={line['ingredient_id']}"
        for line in full["ingredients"]
    )
    return (
        f"{full['title']} [id: {full['id']}] steps_fingerprint={full['steps_fingerprint']}\n"
        f"Method:\n{full['instructions'] or '(none)'}\nIngredients:\n{lines}\n{_fmt_steps(full)}"
    )


@mcp.tool()
async def annotate_recipe_steps(recipe: str, fingerprint: str, steps: list[dict]) -> str:
    """Write a recipe's cook-mode steps: the method as steps, each with the
    ingredients it uses and how much of each *that step* needs, which is what
    cook mode pins beside the step. Call get_cook_steps first for the
    ingredient ids and the fingerprint.

    Each step: {"text": str, "section": str | None, "ingredients":
    [{"ingredient_id": str, "amount": str | None}]}. Keep the recipe's own
    wording (split a long step or join two short ones if it reads better), list
    every ingredient a step touches, and say "amount" when the step uses part
    of a line ("25 g", "half") or is the first to use it; leave it null when
    the food is coming back ("return the chicken"). A 409 means the recipe
    changed since you read it: call get_cook_steps again."""
    try:
        found = (await _resolve_recipes([recipe]))[0]
        fresh = await _call("PUT", f"/recipes/{found['id']}/steps", json={"fingerprint": fingerprint, "steps": steps})
    except ApiError as exc:
        return str(exc)
    return f"Saved. {_fmt_steps(fresh)}"


@mcp.tool()
async def submit_recipe(
    title: str,
    ingredients: list[dict],
    source_url: str | None = None,
    servings: int | None = None,
    prep_minutes: int | None = None,
    cook_minutes: int | None = None,
    instructions: str | None = None,
    tags: list[str] | None = None,
    image_url: str | None = None,
) -> str:
    """Save a recipe you parsed yourself (from a page without JSON-LD) or a
    manual/family recipe. Each ingredient: {"name": str, "quantity": number,
    "unit": str} — metric (g/kg/ml/l), spoons as written (tsp/tbsp) or natural
    counts ('tin', 'clove', 'item'); omit quantity+unit for 'to taste' lines.

    image_url is the recipe's photo, shown on the recipe and in the library —
    worth including. It must be a direct https link to the image file itself
    (the page's og:image or the JSON-LD image usually is), loadable by anyone
    without signing in: not the recipe page, and not a link that only works in
    your session. Without one the app shows a placeholder."""
    payload = {
        "title": title,
        "ingredients": ingredients,
        "source_url": source_url,
        "servings": servings,
        "prep_minutes": prep_minutes,
        "cook_minutes": cook_minutes,
        "instructions": instructions,
        "tags": tags or [],
        "image_url": (image_url or "").strip() or None,
        "parse_source": "ai" if source_url else "manual",
    }
    try:
        recipe = await _call("POST", "/recipes", json=payload)
    except ApiError as exc:
        return str(exc)
    return f"Recipe saved: {_fmt_recipe_summary(recipe)}"


@mcp.tool()
async def set_recipe_image(recipe: str, image_url: str) -> str:
    """Give an existing recipe a photo, change it, or take it away ("" removes
    it). `recipe` is a title or id. The URL must be a direct https link to the
    image file itself, loadable by anyone without signing in — the same rule as
    submit_recipe's image_url.

    Only the photo changes, but like any edit it marks the recipe as edited by
    the household, so reparse_recipe will then refuse it without force=True.
    A recipe whose image_uploaded is true has a photo the household uploaded
    itself, and replacing or removing it deletes that photo for good: ask
    before you do."""
    url = image_url.strip()
    try:
        found = (await _resolve_recipes([recipe]))[0]
        # PATCH leaves out what isn't sent and clears a nullable field sent as
        # null, so {"image_url": null} is how a photo is removed.
        updated = await _call("PATCH", f"/recipes/{found['id']}", json={"image_url": url or None})
    except ApiError as exc:
        return str(exc)
    if not updated.get("image_url"):
        return f"Removed the photo from '{updated['title']}'; the app shows a placeholder."
    return f"Photo set on '{updated['title']}' — the app shows it on the recipe and in the library."


@mcp.tool()
async def update_recipe(
    recipe: str,
    title: str | None = None,
    servings: int | None = None,
    prep_minutes: int | None = None,
    cook_minutes: int | None = None,
    instructions: str | None = None,
    tags: list[str] | None = None,
    image_url: str | None = None,
    ingredients: list[dict] | None = None,
) -> str:
    """Correct a recipe already in the library: a badly parsed ingredient
    line, a wrong title, servings or times, the method, the tags. `recipe` is
    a title or id. Only the fields you pass change; everything left out stays
    as it is. Prefer this to deleting and resubmitting, which loses the
    recipe's cooked history and its place in every meal.

    ingredients REPLACES THE WHOLE LIST, in the same shape submit_recipe takes
    ({"name": str, "quantity": number, "unit": str}; omit quantity+unit for
    'to taste'): read the recipe first and send every line, corrected, not
    just the one you fixed. tags replaces the whole list too. instructions=""
    clears the method; image_url follows set_recipe_image's rules ("" removes
    it, and replacing a photo whose image_uploaded is true deletes that upload
    for good, so ask first).

    The edit marks the recipe as edited by the household, so reparse_recipe
    will refuse to overwrite it without force=True. If a meal using it is on
    the active plan, the shopping list re-syncs to the new ingredients. A new
    method or ingredient list makes assistant-written cook-mode steps
    outdated: offer annotate_recipe_steps afterwards."""
    payload: dict[str, Any] = {
        key: value
        for key, value in {
            "title": title,
            "servings": servings,
            "prep_minutes": prep_minutes,
            "cook_minutes": cook_minutes,
            "tags": tags,
            "ingredients": ingredients,
        }.items()
        if value is not None
    }
    # PATCH clears a nullable field sent as null, so "" is how the method or
    # the photo is taken away; None means "leave it alone" and is not sent.
    if instructions is not None:
        payload["instructions"] = instructions.strip() or None
    if image_url is not None:
        payload["image_url"] = image_url.strip() or None
    try:
        found = (await _resolve_recipes([recipe]))[0]
        if not payload:
            return (
                f"Nothing to change on '{found['title']}'. Pass title, servings, prep_minutes, cook_minutes, "
                "instructions, tags, image_url or ingredients."
            )
        updated = await _call("PATCH", f"/recipes/{found['id']}", json=payload)
    except ApiError as exc:
        return str(exc)
    lines = "\n".join(f"  - {line['name']}{_fmt_qty(line)}" for line in updated.get("ingredients", []))
    return (
        f"Updated ({', '.join(payload)}): {_fmt_recipe_summary(updated)}\n"
        f"Ingredients:\n{lines or '  (none)'}\n"
        "Marked as edited by the household, so a reparse now needs force=True."
    )


@mcp.tool()
async def list_recipes(
    search: str | None = None,
    tag: str | None = None,
    max_total_minutes: int | None = None,
    sort: str = "title",
) -> str:
    """Browse the recipe library, optionally filtered by title text, tag, or
    total time ('what can I cook in 30 minutes?'). sort: 'title' (default),
    'most_cooked' for the household's regulars, or 'least_recently_cooked' for
    'what haven't we had in ages' (never-cooked recipes come first)."""
    params = {
        k: v
        for k, v in {"search": search, "tag": tag, "max_total_minutes": max_total_minutes, "sort": sort}.items()
        if v
    }
    try:
        recipes = await _call("GET", "/recipes", params=params)
    except ApiError as exc:
        return str(exc)
    if not recipes:
        return "No recipes found. Ingest one with ingest_recipe(url) or save one with submit_recipe."
    return "\n".join(f"- {_fmt_recipe_summary(recipe)}" for recipe in recipes)


@mcp.tool()
async def delete_recipe(title: str) -> str:
    """Delete a recipe from the library by title or id (a bad parse, a
    duplicate, something nobody liked). A title that fits several recipes is
    refused with their ids. Refused while a meal still uses the recipe —
    detach it with update_meal(remove_recipes=[...]) first. To fix a bad parse,
    use update_recipe instead: deleting loses the recipe's cooked history."""
    try:
        recipe = (await _resolve_recipes([title]))[0]
        await _call("DELETE", f"/recipes/{recipe['id']}")
    except ApiError as exc:
        return str(exc)
    return f"Deleted '{recipe['title']}' from the library."


# ---------------------------------------------------------------- meals & plan


async def _resolve_freezer(asked: dict[str, int]) -> list[dict]:
    """{"mango chicken": 2} → [{"freezer_item_id": …, "portions": 2}], matching a
    batch id or a name. Portions come from the oldest batch of that name first
    and spill into the next, the way take_from_freezer eats them, and asking
    for more than is there is refused."""
    if not asked:
        return []
    stock = (await _call("GET", "/freezer"))["items"]
    labels = ", ".join(sorted({item["label"] for item in stock})) or "(the freezer is empty)"
    lines = []
    for key, portions in asked.items():
        matches = _pick_all_named(
            key,
            stock,
            "food in the freezer",
            name=lambda item: item["label"],
            describe=_fmt_batch,
            missing=f"No single freezer batch matches '{key}'. In there: {labels}",
        )
        held = sum(item["portions"] for item in matches)
        if portions > held:
            raise ApiError(
                f"Only {held} portion{'' if held == 1 else 's'} of {matches[0]['label']} in the freezer, "
                f"not {portions}. Plan what is there, and make up the rest with another side."
            )
        for item in matches:  # oldest first, as the API lists them
            take = min(item["portions"], portions)
            if take > 0:
                lines.append({"freezer_item_id": item["id"], "portions": take})
                portions -= take
    return lines


def _frozen_label(meal: dict) -> str:
    """ "Mango Chicken ×2" for each batch a meal takes from the freezer."""
    return ", ".join(
        f"{line['label']} ×{line['portions']}" + ("" if line.get("freezer_item_id") else " (eaten up)")
        for line in meal.get("from_freezer") or []
    )


def _slots_label(meal: dict) -> str:
    """ "breakfast or lunch" — every slot a meal can fill."""
    slots = meal.get("slots") or ([meal["slot"]] if meal.get("slot") else [])
    return " or ".join(slots) or "no slot"


@mcp.tool()
async def create_meal(
    name: str,
    slot: str = "dinner",
    recipe_ids: list[str] | None = None,
    loose_ingredients: list[dict] | None = None,
    recipe_scales: dict[str, float] | None = None,
    recipe_servings: dict[str, int] | None = None,
    slots: list[str] | None = None,
    from_freezer: dict[str, int] | None = None,
) -> str:
    """Create a meal — the unit of planning. A meal can combine recipes and
    loose ingredients: 'cottage pie with peas' = the cottage pie recipe plus
    {"name": "frozen peas", "quantity": 200, "unit": "g"} with no recipe.

    from_freezer makes it out of portions already cooked: {"mango chicken": 2}
    (a batch's name from get_freezer, or its id → portions), usually with loose
    sides to round it out (rice, a naan, some greens). Freezer portions put
    nothing on the shopping list; take_from_freezer when they are eaten.

    slots is every time of day the meal can fill — ["breakfast", "lunch"] for
    one that works as either (breakfast, lunch, dinner, snack, other). When
    given it replaces slot; pass [] for none.

    recipe_scales maps a recipe id to a multiplier for batch cooking: {"<id>":
    2} doubles that recipe's quantities on the shopping list, leaving the
    recipe itself and every other meal using it untouched. Confirm scaling with
    the user before applying it.

    recipe_servings says the same thing in portions — {"<id>": 6} of a recipe
    that serves 4 is ×1.5 — which is usually how people ask ('enough for six').
    It needs the recipe to say how many it serves; use recipe_scales for one
    that doesn't. Give a recipe one or the other, not both."""
    scales = {_fold(rid): scale for rid, scale in (recipe_scales or {}).items()}
    servings = {_fold(rid): count for rid, count in (recipe_servings or {}).items()}
    chosen = {_fold(rid) for rid in (recipe_ids or [])}
    strays = [rid for rid in [*(recipe_scales or {}), *(recipe_servings or {})] if _fold(rid) not in chosen]
    if strays:
        return (
            f"Nothing was created: recipe_scales and recipe_servings are keyed by an id that is also in "
            f"recipe_ids, and {', '.join(repr(rid) for rid in strays)} is not."
        )

    def _amount(rid: str) -> dict:
        key = _fold(rid)
        if key in servings:
            return {"recipe_id": rid, "servings": servings[key]}
        return {"recipe_id": rid, "scale": scales.get(key, 1.0)}

    payload = {
        "name": name,
        **({"slots": slots} if slots is not None else {"slot": slot}),
        "recipes": [_amount(rid) for rid in (recipe_ids or [])],
        "loose_ingredients": loose_ingredients or [],
    }
    try:
        payload["from_freezer"] = await _resolve_freezer(from_freezer or {})
        meal = await _call("POST", "/meals", json=payload)
    except ApiError as exc:
        return str(exc)
    frozen = _frozen_label(meal)
    from_the_freezer = f", from the freezer: {frozen}" if frozen else ""
    return f"Meal created: {meal['name']} ({_slots_label(meal)}{from_the_freezer}) [id: {meal['id']}]"


@mcp.tool()
async def update_meal(
    meal_name: str,
    new_name: str | None = None,
    slot: str | None = None,
    add_recipes: list[str] | None = None,
    remove_recipes: list[str] | None = None,
    add_loose_ingredients: list[dict] | None = None,
    remove_loose_ingredients: list[str] | None = None,
    scale_recipes: dict[str, float] | None = None,
    recipe_servings: dict[str, int] | None = None,
    slots: list[str] | None = None,
    add_from_freezer: dict[str, int] | None = None,
    remove_from_freezer: list[str] | None = None,
) -> str:
    """Change an existing meal: rename it, change its slots, add and
    remove recipes and loose sides ('add garlic bread to the cottage pie',
    'nobody eats the peas'), or scale a recipe for batch cooking.
    add_from_freezer {"mango chicken": 2} makes part of it portions from the
    freezer (nothing to buy); remove_from_freezer takes a batch back out of
    the meal by name. The meal and its recipes can be named or given by id; a
    name that fits several, or something to remove or scale that isn't in the
    meal, is refused and nothing changes. If the meal is on the active plan the
    shopping list follows the change: added ingredients appear, removed ones
    come off.

    scale_recipes maps a recipe name or id to a multiplier: {"cottage pie": 2}
    doubles that recipe's quantities on the list without touching the recipe or
    any other meal using it. Ask before changing a scale.

    recipe_servings says it in portions instead — {"cottage pie": 6} feeds six
    from a recipe that serves four — which is how 'we've got people coming' is
    usually meant. It needs the recipe to say how many it serves. Give a recipe
    one or the other, not both.

    slots replaces every slot the meal fills — ["lunch", "dinner"] for 'it
    works for lunch too'; read the meal's current slots first and send the
    whole list. slot alone makes it that one slot only."""
    try:
        meal = await _find_meal(meal_name)
        payload: dict[str, Any] = {}
        if new_name:
            payload["name"] = new_name
        if slots is not None:
            payload["slots"] = slots
        elif slot:
            payload["slot"] = slot

        if add_recipes or remove_recipes or scale_recipes or recipe_servings:
            # Carry the existing scales through: adding garlic bread must not
            # quietly reset the ×2 on the curry.
            scales = {r["id"]: r.get("scale", 1.0) for r in meal["recipes"]}
            portions: dict[str, int] = {}
            recipe_ids = [r["id"] for r in meal["recipes"]]
            added_recipes = []
            for recipe in await _resolve_recipes(add_recipes or []):
                if recipe["id"] not in recipe_ids:
                    added_recipes.append(recipe)
                    recipe_ids.append(recipe["id"])
                    scales.setdefault(recipe["id"], 1.0)
            for term in remove_recipes or []:
                recipe = _recipe_in_meal(term, meal["recipes"], meal, "")
                if recipe["id"] in recipe_ids:
                    recipe_ids.remove(recipe["id"])
            # Keyed by the id each name resolved to, so a part of a title
            # scales the recipe it found rather than being dropped.
            present = [r for r in [*meal["recipes"], *added_recipes] if r["id"] in recipe_ids]
            for asked, into in ((scale_recipes, scales), (recipe_servings, portions)):
                named: dict[str, str] = {}
                for term, requested in (asked or {}).items():
                    recipe = _recipe_in_meal(term, present, meal, " Add it with add_recipes to scale it.")
                    if recipe["id"] in named:
                        raise ApiError(
                            f"'{named[recipe['id']]}' and '{term}' are both '{recipe['title']}'. "
                            "Nothing was changed. Give it one number."
                        )
                    named[recipe["id"]] = term
                    into[recipe["id"]] = requested
            # Portions win where both were asked for, and the API refuses to
            # take the two of them for the same recipe anyway.
            payload["recipes"] = [
                {"recipe_id": rid, "servings": portions[rid]}
                if rid in portions
                else {"recipe_id": rid, "scale": scales.get(rid, 1.0)}
                for rid in recipe_ids
            ]

        if add_loose_ingredients or remove_loose_ingredients:
            # PATCH replaces the whole list, so rebuild it from what's there.
            sides = meal["loose_ingredients"]
            known = ", ".join(line["name"] for line in sides) or "(none)"
            dropped = {
                _fold(line["name"])
                for name in (remove_loose_ingredients or [])
                for line in _pick_all_named(
                    name,
                    sides,
                    f"loose ingredient in '{meal['name']}'",
                    name=lambda line: line["name"],
                    describe=lambda line: line["name"],
                    missing=f"No loose ingredient '{name}' in '{meal['name']}', so nothing was changed. "
                    f"Loose ingredients in it: {known}",
                )
            }
            lines = [
                {"name": line["name"], "quantity": line.get("quantity"), "unit": line.get("unit")}
                for line in sides
                if _fold(line["name"]) not in dropped
            ]
            lines.extend(add_loose_ingredients or [])
            payload["loose_ingredients"] = lines

        if add_from_freezer or remove_from_freezer:
            batches = meal.get("from_freezer") or []
            known = ", ".join(line["label"] for line in batches) or "(none)"
            leaving = [
                line
                for name in (remove_from_freezer or [])
                for line in _pick_all_named(
                    name,
                    batches,
                    f"freezer batch in '{meal['name']}'",
                    name=lambda line: line["label"],
                    ids=lambda line: [line.get("freezer_item_id")],
                    describe=lambda line: line["label"],
                    missing=f"No freezer batch '{name}' in '{meal['name']}', so nothing was changed. "
                    f"Freezer batches in it: {known}",
                )
            ]
            added = await _resolve_freezer(add_from_freezer or {})
            ids = {line["freezer_item_id"] for line in added}
            # A line whose batch was eaten up has no id left, so it is kept by
            # its label; PATCH replaces the list, and anything left out goes.
            kept = [
                {"freezer_item_id": line["freezer_item_id"], "portions": line["portions"]}
                if line.get("freezer_item_id")
                else {"label": line["label"], "portions": line["portions"]}
                for line in batches
                if line not in leaving and line.get("freezer_item_id") not in ids
            ]
            payload["from_freezer"] = kept + added

        if not payload:
            return (
                f"Nothing to change on '{meal['name']}'. Pass new_name, slots, add_recipes, "
                "remove_recipes, add_loose_ingredients, remove_loose_ingredients, add_from_freezer "
                "or remove_from_freezer."
            )
        updated = await _call("PATCH", f"/meals/{meal['id']}", json=payload)
    except ApiError as exc:
        return str(exc)
    recipes = ", ".join(r["title"] for r in updated["recipes"]) or "no recipes"
    sides = ", ".join(line["name"] for line in updated["loose_ingredients"]) or "no sides"
    frozen = _frozen_label(updated)
    from_the_freezer = f"; from the freezer: {frozen}" if frozen else ""
    return (
        f"Updated '{updated['name']}' ({_slots_label(updated)}): {recipes}; on the side: {sides}"
        f"{from_the_freezer}. The shopping list has been re-synced."
    )


@mcp.tool()
async def delete_meal(meal_name: str) -> str:
    """Delete a meal from the library entirely, by name or id. A name that fits
    several meals is refused with their ids. It comes off any active plan
    first and its shopping-list contributions are removed. The cooked history
    is kept — 'how often did we make this' survives the delete."""
    try:
        meal = await _find_meal(meal_name)
        await _call("DELETE", f"/meals/{meal['id']}")
    except ApiError as exc:
        return str(exc)
    return f"Deleted '{meal['name']}'. Any plan and shopping-list entries were cleaned up."


@mcp.tool()
async def get_plan() -> str:
    """The current plan — this week's meal options grouped by slot ("Breakfast
    or lunch" for a meal that fits either). These are options, not a
    schedule: nothing is tied to a day."""
    try:
        plan = await _call("GET", "/plans/current")
    except ApiError as exc:
        return f"{exc}\nCreate one with create_plan(label)."
    by_slot: dict[str, list[str]] = {}
    for entry in plan["meals"]:
        meal = entry["meal"]
        cooked = " ✔ cooked" if entry["cooked_at"] else ""
        recipes = ", ".join(r["title"] for r in meal["recipes"])
        # "what can I cook tonight?" needs cook times next to the options
        minutes = [
            (r.get("prep_minutes") or 0) + (r.get("cook_minutes") or 0)
            for r in meal["recipes"]
            if (r.get("prep_minutes") or 0) + (r.get("cook_minutes") or 0) > 0
        ]
        time_note = f", {max(minutes)} min" if minutes else ""
        frozen = _frozen_label(meal)
        parts = [part for part in (recipes, f"🧊 {frozen}" if frozen else "") if part]
        detail = f" ({', '.join(parts)}{time_note})" if parts else ""
        slot_label = _slots_label(meal)
        by_slot.setdefault("other" if slot_label == "no slot" else slot_label, []).append(
            f"{meal['name']}{detail}{cooked}"
        )
    lines = [f"Plan: {plan['label']} [id: {plan['id']}]"]
    for slot, meals in by_slot.items():
        lines.append(f"{slot.capitalize()}:")
        lines.extend(f"  - {meal}" for meal in meals)
    if not plan["meals"]:
        lines.append("(no meals yet — add_meal_to_plan)")
    return "\n".join(lines)


@mcp.tool()
async def create_plan(label: str, copy_from_plan_id: str | None = None) -> str:
    """Start a new weekly-ish plan, e.g. 'w/c 27 July'. Pass copy_from_plan_id
    to start from a previous week's options."""
    payload: dict[str, Any] = {"label": label}
    if copy_from_plan_id:
        payload["copy_from_plan_id"] = copy_from_plan_id
    try:
        plan = await _call("POST", "/plans", json=payload)
    except ApiError as exc:
        return str(exc)
    return f"Plan created: {plan['label']} [id: {plan['id']}] with {len(plan['meals'])} meals"


@mcp.tool()
async def add_meal_to_plan(meal_id: str) -> str:
    """Add a meal to the current plan. All its ingredients land on the
    shopping list automatically, merged into existing lines where units match."""
    try:
        plan = await _call("GET", "/plans/current")
        await _call("POST", f"/plans/{plan['id']}/meals", json={"meal_id": meal_id})
    except ApiError as exc:
        return str(exc)
    return "Added. The shopping list has been updated."


async def _find_plan_entry(meal_name: str) -> tuple[dict, dict]:
    """The current plan and the entry for one meal on it. Whole names only
    (or a meal id): these tools never guessed from part of one."""
    plan = await _call("GET", "/plans/current")
    known = ", ".join(e["meal"]["name"] for e in plan["meals"]) or "(plan is empty)"
    entry = _pick(
        meal_name,
        plan["meals"],
        "meal in the current plan",
        name=lambda e: e["meal"]["name"],
        ids=lambda e: [e["id"], e["meal"].get("id")],
        describe=lambda e: (
            f"{e['meal']['name']} ({_slots_label(e['meal'])}{', marked cooked' if e.get('cooked_at') else ''}) "
            f"[id: {e['meal'].get('id') or e['id']}]"
        ),
        missing=f"No meal called '{meal_name}' in the current plan. Meals in plan: {known}",
        partial=False,
    )
    return plan, entry


@mcp.tool()
async def remove_meal_from_plan(meal_name: str) -> str:
    """Remove a meal option from the current plan by name ('scratch the
    burgers'). Its shopping-list contributions are decremented; ad-hoc items
    are untouched."""
    try:
        plan, entry = await _find_plan_entry(meal_name)
        await _call("DELETE", f"/plans/{plan['id']}/meals/{entry['id']}")
    except ApiError as exc:
        return str(exc)
    return f"Removed '{entry['meal']['name']}' from the plan and updated the shopping list."


@mcp.tool()
async def mark_meal_cooked(meal_name: str) -> str:
    """Mark a meal in the current plan as cooked."""
    try:
        plan, entry = await _find_plan_entry(meal_name)
        await _call("POST", f"/plans/{plan['id']}/meals/{entry['id']}/cooked")
    except ApiError as exc:
        return str(exc)
    return f"Marked '{entry['meal']['name']}' as cooked."


@mcp.tool()
async def undo_meal_cooked(meal_name: str) -> str:
    """Take back a 'cooked' that shouldn't have been recorded — a mis-tap, or
    one you marked in error. The meal is un-ticked and the cooking leaves the
    record, so its count and every one of its recipes' counts come back down.

    For a mistake, not for un-eating something: it deletes that cooking rather
    than logging a correction. Only the cooking on this plan is affected; the
    same meal cooked another week keeps its count."""
    try:
        plan, entry = await _find_plan_entry(meal_name)
        await _call("DELETE", f"/plans/{plan['id']}/meals/{entry['id']}/cooked")
    except ApiError as exc:
        return str(exc)
    return f"'{entry['meal']['name']}' is no longer marked cooked, and its count is back down."


# ---------------------------------------------------------------- freezer


def _fmt_batch(item: dict) -> str:
    count = item["portions"]
    portions = f"{count} portion" + ("" if count == 1 else "s")
    note = f" — {item['note']}" if item.get("note") else ""
    origin = "" if item.get("meal_id") or item.get("recipe_id") else " (free text)"
    return f"{item['label']}: {portions}, frozen {item['frozen_on']}{note}{origin} [id: {item['id']}]"


async def _resolve_freezer_subject(name: str) -> tuple[dict[str, str], str]:
    """Meals first, then recipes; an id or an exact name beats a partial one,
    and a partial match only counts when it is the only one. Anything else is
    free text — which is the right answer for food that never came through the
    plan, so no error here, just the payload and a word for the reply. The one
    error is two meals (or two recipes) with exactly this name."""
    wanted = _fold(name)
    meals = [{"id": m["id"], "name": m["name"], "kind": "meal"} for m in await _call("GET", "/meals")]
    recipes = [{"id": r["id"], "name": r["title"], "kind": "recipe"} for r in await _call("GET", "/recipes")]
    everything = meals + recipes

    def option(subject: dict) -> str:
        return f"the {subject['kind']} '{subject['name']}' [id: {subject['id']}]"

    matches = [s for s in everything if s["id"] == wanted]
    matches = matches or [m for m in meals if _fold(m["name"]) == wanted]
    matches = matches or [r for r in recipes if _fold(r["name"]) == wanted]
    if len(matches) > 1:
        pass_next = "the id of the one it is, or as_text=True to link it to neither"
        raise _ambiguous(name, matches, matches[0]["kind"], option, pass_next)
    partial = [s for s in everything if wanted in _fold(s["name"])]
    if not matches and len(partial) == 1:
        matches = partial
    if matches:
        found = matches[0]
        return {f"{found['kind']}_id": found["id"]}, f"linked to the {found['kind']} '{found['name']}'"
    if partial:
        options = "; ".join(option(s) for s in partial)
        return {"label": name.strip()}, f"as free text, because the name fits more than one: {options}"
    return {"label": name.strip()}, "as free text — no meal or recipe by that name"


@mcp.tool()
async def get_freezer() -> str:
    """What is in the freezer: the running tab of cooked portions waiting to be
    eaten, oldest batch first. Read this when the user asks what to eat or
    what to cook — a portion already made beats a shopping trip — and when
    they ask what's in the freezer."""
    try:
        stock = await _call("GET", "/freezer")
    except ApiError as exc:
        return str(exc)
    if not stock["items"]:
        return "The freezer is empty — nothing recorded, anyway. add_to_freezer(name, portions) when a batch goes in."
    lines = [_fmt_batch(item) for item in stock["items"]]
    batches = len(stock["items"])
    lines.append(
        f"{stock['total_portions']} portions in {batches} batch{'' if batches == 1 else 'es'}. "
        "Oldest first — eat from the top."
    )
    return "\n".join(lines)


@mcp.tool()
async def add_to_freezer(
    name: str,
    portions: int = 1,
    note: str | None = None,
    frozen_on: str | None = None,
    as_text: bool = False,
) -> str:
    """Put a batch in the freezer — "four portions of chilli went in the freezer".
    `name` is matched against the household's meals, then its recipes (an id or
    an exact name first, then a single partial match) so the batch stays linked
    to what it is; anything else is recorded as free text, which is right for
    food that never came through the plan ("mum's lasagne", "chicken stock"). `as_text=True` keeps a name as free text even when it would match
    something. `frozen_on` is YYYY-MM-DD and defaults to today. Every call is a
    new batch, never a merge — two batches frozen apart are two things to eat
    oldest-first, and get_freezer totals them. Nothing else changes: the
    cooking was already recorded when the meal was marked cooked."""
    if not name.strip():
        return "Say what went in — a meal, a recipe, or a name for it."
    if portions < 1:
        return "Portions has to be at least 1 — a batch of nothing is not in the freezer."
    payload: dict[str, Any] = {"portions": portions}
    if note:
        payload["note"] = note
    if frozen_on:
        payload["frozen_on"] = frozen_on
    try:
        if as_text:
            subject, origin = {"label": name.strip()}, "as free text"
        else:
            subject, origin = await _resolve_freezer_subject(name)
        payload.update(subject)
        item = await _call("POST", "/freezer", json=payload)
    except ApiError as exc:
        return str(exc)
    count = item["portions"]
    return (
        f"In it goes: {item['label']}, {count} portion{'' if count == 1 else 's'}, "
        f"frozen {item['frozen_on']} ({origin})."
    )


@mcp.tool()
async def take_from_freezer(name: str, portions: int = 1, all_of_it: bool = False) -> str:
    """Take portions out of the freezer to eat — "we had the chilli from the
    freezer". Matches the food by name and takes from its oldest batch first,
    spilling into the next when one runs out; a batch disappears when its last
    portion goes. A name that fits more than one food is refused. A batch id
    from get_freezer takes from that batch alone. Taking more than there is
    takes what there is. `all_of_it` removes every batch of that food outright:
    binned, given away, or never there. This is not a cooking and records none:
    the meal was marked cooked when the batch was made."""
    if not name.strip():
        return "Say which batch — get_freezer() lists what is in there."
    if portions < 1 and not all_of_it:
        return "Portions has to be at least 1; all_of_it=True takes a whole batch out."
    try:
        stock = await _call("GET", "/freezer")
        known = ", ".join(sorted({item["label"] for item in stock["items"]})) or "(the freezer is empty)"
        matches = _pick_all_named(
            name,
            stock["items"],
            "food in the freezer",
            name=lambda item: item["label"],
            describe=_fmt_batch,
            missing=f"Nothing called '{name}' in the freezer. In there: {known}",
        )
        label = matches[0]["label"]
        held = sum(item["portions"] for item in matches)
        if all_of_it:
            for item in matches:
                await _call("DELETE", f"/freezer/{item['id']}")
            return f"{label} is out of the freezer — {held} portion{'' if held == 1 else 's'} gone from the tab."
        to_take = portions
        for item in matches:  # oldest first, as the API lists them
            if to_take <= 0:
                break
            take = min(item["portions"], to_take)
            await _call("POST", f"/freezer/{item['id']}/take", json={"portions": take})
            to_take -= take
    except ApiError as exc:
        return str(exc)
    taken = portions - max(to_take, 0)
    left = held - taken
    if left == 0:
        return f"That was the last of the {label} — {taken} portion{'' if taken == 1 else 's'} out, none left."
    return f"Took {taken} portion{'' if taken == 1 else 's'} of {label}; {left} left in the freezer."


# ---------------------------------------------------------------- shopping list


@mcp.tool()
async def get_shopping_list(include_staples: bool = False) -> str:
    """The live shopping list in store-walking order, grouped by aisle.
    Checked-off items show ✔. Set include_staples=true for a pre-shop staples
    check (staples are hidden by default); mark any the household is low on
    with need_staple."""
    try:
        data = await _call("GET", "/shopping-list", params={"include_staples": include_staples})
    except ApiError as exc:
        return str(exc)
    if not data["items"]:
        note = f" ({data['hidden_staples']} staples hidden)" if data["hidden_staples"] else ""
        return f"The shopping list is empty{note}."
    lines: list[str] = []
    current_aisle = None
    for item in data["items"]:
        if item["aisle"] != current_aisle:
            current_aisle = item["aisle"]
            lines.append(f"\n{item['aisle']} {item['aisle_label']}")
        tick = "✔ " if item["checked"] else ""
        needed_by = {s["meal_name"] for s in item["sources"] if s["meal_name"]}
        why = f"  (for: {', '.join(sorted(needed_by))})" if needed_by else ""
        lines.append(f"  {tick}{item['name']}{_fmt_qty(item)}{why}{_fmt_value(item)}")
    if data["hidden_staples"]:
        lines.append(
            f"\n({data['hidden_staples']} staples hidden — call with include_staples=true to check them, "
            "then need_staple(name) for any that are running low)"
        )
    return "\n".join(lines).strip()


@mcp.tool()
async def add_to_list(name: str, quantity: float | None = None, unit: str | None = None) -> str:
    """Quickly add an ad-hoc item ('we're out of milk'). Metric, spoons or
    natural units: add_to_list('milk', 2, 'l') or add_to_list('bin bags')."""
    payload: dict[str, Any] = {"id": str(uuid.uuid4()), "name": name}
    if quantity is not None:
        payload["quantity"] = quantity
        payload["unit"] = unit
    try:
        item = await _call("POST", "/shopping-list/items", json=payload)
    except ApiError as exc:
        return str(exc)
    note = ""
    if item.get("is_staple") and not item.get("staple_needed"):
        note = f" NB: it's a staple, hidden from the main list — need_staple('{item['name']}') surfaces it."
    return f"On the list: {item['name']}{_fmt_qty(item)} ({item['aisle']} {item['aisle_label']}){note}"


def _fmt_item_option(item: dict) -> str:
    return f"{item['name']} ({item.get('display') or 'no qty'}) [id: {item['id']}]"


async def _list_items(name: str) -> tuple[list[dict], str]:
    """Every line, staples and already-haves included, and the miss for `name`."""
    data = await _call("GET", "/shopping-list", params={"include_staples": True, "include_excluded": True})
    names = ", ".join(sorted({i["name"] for i in data["items"]})) or "(list is empty)"
    return data["items"], f"no list item matching '{name}'. Items on the list: {names}"


async def _find_item(name: str) -> dict:
    items, missing = await _list_items(name)
    return _pick(name, items, "list line", name=lambda i: i["name"], describe=_fmt_item_option, missing=missing)


@mcp.tool()
async def check_off(item_name: str) -> str:
    """Tick an item off while shopping. A food can have two lines in different
    units; that is refused with each line's id, which works here as the name."""
    try:
        item = await _find_item(item_name)
        await _call("PATCH", f"/shopping-list/items/{item['id']}", json={"checked": True})
    except ApiError as exc:
        return str(exc)
    return f"Checked off {item['name']}."


@mcp.tool()
async def mark_already_have(item_name: str) -> str:
    """Mark an item 'already have it' (e.g. onions in the cupboard) — it drops
    off this shop without losing which meals need it."""
    try:
        item = await _find_item(item_name)
        await _call("PATCH", f"/shopping-list/items/{item['id']}", json={"excluded": True})
    except ApiError as exc:
        return str(exc)
    return f"Marked {item['name']} as already-have — hidden from this shop."


@mcp.tool()
async def need_staple(item_name: str, needed: bool = True) -> str:
    """Staples check: mark a staple the household is low on as needed this
    shop — just that item joins the main list in its aisle; the other staples
    stay hidden. Undo with needed=false ('have it after all')."""
    try:
        items, missing = await _list_items(item_name)
        # A staple is one thing to look for in the cupboard however many lines
        # it has (salt in g and in ml), so every line of it is marked (Q28).
        lines = _pick_all_named(
            item_name, items, "list item", name=lambda i: i["name"], describe=_fmt_item_option, missing=missing
        )
        if not lines[0].get("is_staple"):
            return f"{lines[0]['name']} isn't a staple — it's on the main list already."
        for line in lines:
            await _call("PATCH", f"/shopping-list/items/{line['id']}", json={"staple_needed": needed})
    except ApiError as exc:
        return str(exc)
    item = lines[0]
    if needed:
        return f"{item['name']}{_fmt_qty(item)} added to this shop's list ({item['aisle']} {item['aisle_label']})."
    return f"{item['name']} hidden again — it'll wait for the next staples check."


@mcp.tool()
async def finish_shop(keep_unbought: bool = True) -> str:
    """Archive the current shopping list after a shop and start a new one.
    Anything not ticked off carries over to the new list. Pass
    keep_unbought=False only when the user wants a completely blank list:
    unticked items are then archived too."""
    try:
        path = "/shopping-list/clear-basket" if keep_unbought else "/shopping-list/archive"
        result = await _call("POST", path)
    except ApiError as exc:
        return str(exc)
    new_list = f"[id: {result['new_list_id']}]"
    if not keep_unbought:
        return f"List archived; blank list started {new_list}."
    kept = result["kept_items"]
    if kept == 0:
        return f"Shop finished. Nothing was left to get, so the new list is empty {new_list}."
    return f"Shop finished. New list started with {kept} {'item' if kept == 1 else 'items'} still to get {new_list}."


# ---------------------------------------------------------------- supermarkets


def _fmt_market(market: dict) -> str:
    active = "  ← active (the list sorts for this store)" if market["is_active"] else ""
    # Where the store is gets set in the apps (a map search, or the web's
    # "where I am now"); an assistant only needs to know one is saved.
    located = "  📍" if market.get("latitude") is not None else ""
    return f"{market['name']}: {' '.join(market['aisle_order'])}{located}{active}"


@mcp.tool()
async def list_supermarkets() -> str:
    """The household's saved supermarkets and their aisle walking orders.
    The active one is the order the shopping list sorts in; none active means
    the default store-walking order."""
    try:
        markets = await _call("GET", "/supermarkets")
    except ApiError as exc:
        return str(exc)
    if not markets:
        return (
            "No supermarkets saved — the list uses the default store-walking order. "
            "save_supermarket(name, aisle_order) records how the user walks a real store."
        )
    lines = [_fmt_market(market) for market in markets]
    if not any(market["is_active"] for market in markets):
        lines.append("(none active — the list is on the default store-walking order)")
    return "\n".join(lines)


@mcp.tool()
async def switch_supermarket(name: str) -> str:
    """Sort the shopping list for a different store — worth doing when the
    user says where they're shopping ("I'm at Aldi"). Pass 'default' to go
    back to the built-in order. Stores must be saved first (list_supermarkets
    / save_supermarket)."""
    wanted = name.lower().strip()
    try:
        markets = await _call("GET", "/supermarkets")
        if wanted in ("default", "none"):
            active = [market for market in markets if market["is_active"]]
            if not active:
                return "Already on the default store-walking order."
            await _call("PATCH", f"/supermarkets/{active[0]['id']}", json={"is_active": False})
            return "Back to the default store-walking order."
        names = ", ".join(market["name"] for market in markets)
        found = _pick(
            name,
            markets,
            "supermarket",
            name=lambda market: market["name"],
            describe=lambda market: f"{market['name']} [id: {market['id']}]",
            missing=f"No supermarket called '{name}'. Saved: {names}. Or save_supermarket to add it."
            if names
            else f"No supermarkets saved yet — save_supermarket('{name}', [...]) creates one.",
            partial=False,
        )
        await _call("PATCH", f"/supermarkets/{found['id']}", json={"is_active": True})
    except ApiError as exc:
        return str(exc)
    return f"Shopping list now sorts for {found['name']}."


@mcp.tool()
async def save_supermarket(name: str, aisle_order: list[str], make_active: bool = True) -> str:
    """Save a supermarket's aisle walking order (creating it if new) — use
    when the user describes how they walk a store ("in our Tesco the frozen
    aisles come first"). aisle_order is aisle emojis first-to-last; aisles
    left out keep their usual place at the end. Valid: 🥬 🍞 🥩 ❄️ 🥛 🥫 🍝
    🌶️ 🥤 🍫 🧊 🧼 🧴 ❓. By default the list starts sorting for the store
    straight away (make_active)."""
    try:
        markets = await _call("GET", "/supermarkets")
        existing = [market for market in markets if market["name"].lower() == name.lower().strip()]
        if existing:
            patch: dict[str, Any] = {"aisle_order": aisle_order}
            if make_active:
                patch["is_active"] = True
            saved = await _call("PATCH", f"/supermarkets/{existing[0]['id']}", json=patch)
            verb = "updated"
        else:
            saved = await _call(
                "POST",
                "/supermarkets",
                json={"name": name.strip(), "aisle_order": aisle_order, "is_active": make_active},
            )
            verb = "saved"
    except ApiError as exc:
        return str(exc)
    active = " — the list now sorts for it" if saved["is_active"] else ""
    return f"{saved['name']} {verb}: {' '.join(saved['aisle_order'])}{active}"


async def _find_ingredient(name: str) -> dict:
    # A row stored under exactly this name wins. Names written before today's
    # folding rules are stored as they were, and they are what
    # find_duplicate_ingredients reports as `unfolded`: folding "soft goat'
    # cheese" resolves to the new "soft goat's cheese", so without this a
    # rename could never name the row it is renaming.
    wanted = name.lower().strip()
    if not wanted:
        # A blank search returns the whole catalogue, and the first row of it
        # is nobody's answer.
        raise ApiError("Say which ingredient: the name was blank, so nothing was changed.")
    ingredients = await _call("GET", "/ingredients", params={"search": wanted})
    exact = [i for i in ingredients if i["name"] == wanted]
    if exact:
        return exact[0]
    # Otherwise fold the lookup the way a write would — "mint leaves" is filed
    # under "mint" — rather than guessing at a near miss here ("olive oil"
    # must not resolve to "olive oil spray").
    resolved = await _call("GET", "/ingredients", params={"name": name})
    if resolved:
        return resolved[0]
    names = ", ".join(i["name"] for i in ingredients) or "none like that"
    raise ApiError(f"No ingredient '{name}' (similar: {names}).")


@mcp.tool()
async def set_ingredient_aisle(ingredient_name: str, aisle_emoji: str, is_staple: bool | None = None) -> str:
    """Tag an ingredient's supermarket aisle (❓ items need this) and
    optionally flag it as a staple. Valid aisles: 🥬 fruit & veg, 🍞 bakery,
    🥩 meat & fish, ❄️ chilled (dips, fresh pasta — the cabinet, not the
    freezer), 🥛 dairy, 🥫 tins & jars, 🍝 dry goods, 🌶️ herbs & spices,
    🥤 drinks, 🍫 snacks, 🧊 frozen, 🧼 toiletries (shower gel, razor
    blades…), 🧴 household."""
    try:
        ingredient = await _find_ingredient(ingredient_name)
        patch: dict[str, Any] = {"aisle": aisle_emoji}
        if is_staple is not None:
            patch["is_staple"] = is_staple
        updated = await _call("PATCH", f"/ingredients/{ingredient['id']}", json=patch)
    except ApiError as exc:
        return str(exc)
    staple = " (staple)" if updated["is_staple"] else ""
    return f"{updated['name']} → {updated['aisle']} {updated['aisle_label']}{staple}"


@mcp.tool()
async def set_ingredient_value(ingredient_name: str, tier: str, why: str | None = None) -> str:
    """Record whether the premium version of an ingredient is worth the money,
    so it shows up on the shopping list at the shelf. tier: 'premium' (worth
    paying up for — olive oil, parmesan, chocolate), 'budget' (own-brand is
    fine — plain flour, tinned tomatoes for a long braise), or 'any' (clears
    the advice). `why` is a short reason shown with the item ("the cheap stuff
    goes bitter"); pass "" to clear it. Only set this when the household has
    said so or asked you to decide — don't guess on their behalf."""
    try:
        ingredient = await _find_ingredient(ingredient_name)
        patch: dict[str, Any] = {"value_tier": tier}
        if why is not None:
            patch["value_note"] = why
        elif tier == "any":
            patch["value_note"] = ""  # clearing the tier clears the stale reason with it
        updated = await _call("PATCH", f"/ingredients/{ingredient['id']}", json=patch)
    except ApiError as exc:
        return str(exc)
    if updated["value_tier"] == "any":
        return f"{updated['name']}: no strong opinion — buy whatever."
    badge = "⭐" if updated["value_tier"] == "premium" else "💷"
    note = f" — {updated['value_note']}" if updated.get("value_note") else ""
    return f"{updated['name']} → {badge} {updated['value_tier_label'].lower()}{note}"


@mcp.tool()
async def list_ingredients_by_value(tier: str = "premium") -> str:
    """The household's buying-advice list: which ingredients they've decided
    are worth paying up for ('premium') and which to buy own-brand
    ('budget')."""
    try:
        ingredients = await _call("GET", "/ingredients", params={"value_tier": tier})
    except ApiError as exc:
        return str(exc)
    if not ingredients:
        return f"Nothing tagged '{tier}' yet — set_ingredient_value(name, '{tier}') records one."
    lines = [f"  {i['name']}" + (f" — {i['value_note']}" if i.get("value_note") else "") for i in ingredients]
    return f"Tagged '{tier}':\n" + "\n".join(lines)


@mcp.tool()
async def find_duplicate_ingredients() -> str:
    """Find ingredients in the household's catalogue that are the same food
    filed under two names — "mint" and "mint leaves", "garlic" and "garlic
    cloves" — which is why the shopping list shows them as two lines.

    New recipes and list additions are folded to one name automatically, so
    this reports what was written before that, and anything the folding rules
    are too cautious to claim. Fold a group with `merge_ingredients`. Worth
    running before a big shop, or when the user says the list looks
    repetitive."""
    try:
        report = await _call("GET", "/ingredients/duplicates")
    except ApiError as exc:
        return str(exc)
    lines = []
    for group in report["groups"]:
        others = ", ".join(f"'{d['name']}'" for d in group["duplicates"])
        lines.append(f"  '{group['keeper']['name']}' ← {others}")
    for entry in report["unfolded"]:
        lines.append(f"  '{entry['ingredient']['name']}' would now be filed as '{entry['canonical_name']}'")
    if not lines:
        return "No duplicate ingredients — every food in the catalogue is filed under one name."
    return (
        "Same food, more than one name:\n"
        + "\n".join(lines)
        + "\n\nmerge_ingredients(keep, duplicates=[...]) folds them together. Check with the "
        "user before merging anything you are not sure is the same thing to buy."
    )


@mcp.tool()
async def merge_ingredients(keep: str, duplicates: list[str]) -> str:
    """Fold duplicate ingredients into one. `keep` is the name to keep — it
    does not have to exist yet, which is how you also rename a lone badly-named
    ingredient ("garlic cloves" → keep="garlic", duplicates=["garlic cloves"]).

    Recipe lines, meals and shopping-list lines all follow the merge, and list
    lines in the same unit are combined. The kept ingredient's aisle, staple
    flag and buying advice are left alone.

    This is not reversible, so only merge things that are the same thing to
    buy. "beef mince" and "minced beef", yes. "garlic" and "garlic bread", no.
    When the user has not asked for a specific merge, confirm it first."""
    if not keep.strip() or not all(name.strip() for name in duplicates):
        return "Name every ingredient in the merge: one was blank, so nothing was merged."
    try:
        keeper = await _call("POST", "/ingredients", json={"name": keep})
        duplicate_ids = []
        for name in duplicates:
            found = await _find_ingredient(name)
            if found["id"] != keeper["id"]:
                duplicate_ids.append(found["id"])
        if not duplicate_ids:
            return f"Nothing to merge — '{keeper['name']}' is already the only name for it."
        result = await _call("POST", f"/ingredients/{keeper['id']}/merge", json={"duplicate_ids": duplicate_ids})
    except ApiError as exc:
        return str(exc)
    return f"Merged {result['merged']} into '{result['ingredient']['name']}' — one line on the list from now on."


@mcp.tool()
async def delete_ingredient(name: str) -> str:
    """Remove an ingredient from the household's catalogue — junk a bad parse
    left behind ("/3½oz vermicelli rice noodles"), a typo'd add, an experiment.

    Refused while any recipe, meal or shopping-list line still references it;
    the error says what does. For a misparse or duplicate of a real food,
    merge_ingredients(keep=..., duplicates=[...]) is usually the better tool —
    it repoints those references at the right ingredient and deletes the junk
    row in one move. Deleting also discards the row's aisle and buying advice,
    so don't use it to tidy an ingredient the household may buy again."""
    try:
        ingredient = await _find_ingredient(name)
        await _call("DELETE", f"/ingredients/{ingredient['id']}")
    except ApiError as exc:
        return str(exc)
    return f"Deleted '{ingredient['name']}' from the catalogue."


# --------------------------------------------------------------------- limits


def _fmt_allowance(row: dict) -> str:
    name = row["resource"].replace("_", " ")
    if row["used"] is None:
        # Scoped to one meal or one plan, so there is no household-wide "used".
        return f"{name}: at most {row['limit']:,} {row['scope']}"
    return f"{name}: {row['used']:,} of {row['limit']:,} used, {row['remaining']:,} left"


@mcp.tool()
async def check_limits() -> str:
    """What this server allows the household, and how much is left.

    **Check this before a bulk import** — dozens of recipe links, a library
    migration, a script that creates meals in a loop. Most servers cap nothing
    and say so in one line; where a server does cap something, this is how many
    more you can create before the writes start being refused. Reading it first
    is the difference between importing what fits and stopping half way through
    with a hundred left over.
    """
    try:
        data = await _call("GET", "/limits")
    except ApiError as exc:
        return str(exc)
    # `limited` is about the server; the rows are about this household, and a
    # deployment can have configured a tier this one is not on.
    rows = [row for row in data["resources"] if row["limit"] is not None]
    if not data["limited"] or not rows:
        return "Nothing is capped here — import as much as you like."
    lines = [f"This household is on the {data['tier']} tier."]
    lines += [_fmt_allowance(row) for row in rows]
    spent = [row["resource"].replace("_", " ") for row in rows if row["remaining"] == 0]
    if spent:
        lines.append(
            f"Already at the limit for {', '.join(spent)} — creating more will be refused, so say so "
            "rather than retrying."
        )
    return "\n".join(lines)


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> Response:
    """Liveness for the container healthcheck and the Traefik load balancer."""
    return PlainTextResponse("ok")


def http_app_settings() -> dict[str, Any]:
    """Remote-mode settings for the streamable-HTTP app. Bind beyond loopback
    (Traefik fronts us), and go stateless so restarts and replicas never strand
    a session.

    transport_security=None drops the SDK's DNS-rebinding allowlist, which it
    would otherwise auto-enable — but only for a loopback host, so passing the
    real bind address is what disables it. Our Host header is the public domain,
    not localhost. Since SDK 2.0 these are per-app arguments rather than
    mutations of a settings object, so the tests build the app through this
    same function to get the deployed configuration."""
    return {
        "host": os.environ.get("MEALS_MCP_HOST", "0.0.0.0"),
        "stateless_http": True,
        "transport_security": None,
    }


# ------------------------------------------------------------- OAuth (Q27)

#: The one scope the API's authorization server issues (app/services/oauth.py).
OAUTH_SCOPE = "meals"


class ApiTokenVerifier(TokenVerifier):
    """Asks the API whose token this is, by presenting it to `GET /auth/me`.

    That is the whole check, and it is deliberately the API's rather than
    ours: an OAuth access token and a personal API token are both just
    credentials the API accepts, so both pass here unchanged, and this server
    never learns anything it could misuse. The API is the authorization server
    for exactly one resource, this one, and refuses to issue a token naming
    any other, which is the audience binding (RFC 8707) the spec asks for.
    A transport failure raises rather than answering None: an API that is down
    must not tell every connected client to sign in again."""

    async def verify_token(self, token: str) -> AccessToken | None:
        async with httpx.AsyncClient(
            base_url=os.environ.get("MEALS_API_URL", "http://localhost:8000"), timeout=10
        ) as client:
            response = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 401:
            return None
        response.raise_for_status()
        return AccessToken(token=token, client_id="meals", scopes=[OAUTH_SCOPE], subject=str(response.json().get("id")))


def public_origin(value: str) -> str:
    """MEALS_PUBLIC_URL as `scheme://host[:port]`, or a ValueError naming the
    problem. The same rule as the API's PUBLIC_URL (`app/config.py`): an
    origin only, because the metadata path is appended to it."""
    parts = urlsplit(value.strip())
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("MEALS_PUBLIC_URL must be an absolute http(s) URL, such as https://meals.example.org")
    if parts.path not in ("", "/") or parts.query or parts.fragment or "?" in value or "#" in value:
        raise ValueError("MEALS_PUBLIC_URL must be an origin only, with no path, query or fragment")
    if parts.username is not None or parts.password is not None:
        raise ValueError("MEALS_PUBLIC_URL must not carry a username or password")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("MEALS_PUBLIC_URL has a port that is not a number") from exc
    host = parts.hostname
    if ":" in host:  # an IPv6 literal keeps its brackets
        host = f"[{host}]"
    return f"{parts.scheme.lower()}://{host}" + (f":{port}" if port is not None else "")


def _public_base(headers: Headers, scope: Scope, pinned: str | None = None) -> str:
    """The origin the caller used, through Traefik or not: the same reading of
    the forwarded headers as the API's `base_url`, so the 401 names the
    metadata URL the API will actually answer on. A pinned origin (the API's
    PUBLIC_URL, or MEALS_PUBLIC_URL in its own container) wins over the
    headers, which a proxy may have let the caller choose (#252)."""
    if pinned:
        return pinned
    scheme = (headers.get("x-forwarded-proto") or scope.get("scheme", "http")).split(",")[0].strip()
    host = (headers.get("x-forwarded-host") or headers.get("host") or "localhost").split(",")[0].strip()
    return f"{scheme}://{host}"


class RequireCallerToken:
    """ASGI wrapper: requests to the MCP endpoint need a token the API accepts.

    Without one the answer is a real HTTP 401 with `WWW-Authenticate: Bearer
    resource_metadata=...` (RFC 9728), which is what starts an MCP client's
    OAuth flow; a tool-level "authentication failed" string never would. The
    SDK has its own version of this, but it fixes the resource URL when the
    app is built, and this one is served under whatever public origin the
    request came in on, like `/skill`. Only the MCP path is guarded, so the
    container's /healthz stays open to the load balancer."""

    def __init__(self, app: ASGIApp, verifier: TokenVerifier, path: str, public_url: str | None = None) -> None:
        self.app = app
        self.verifier = verifier
        self.path = path
        self.public_url = public_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != self.path or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        scheme, _, token = headers.get("authorization", "").partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            await self._challenge(scope, receive, send, headers, None)
            return
        try:
            verified = await self.verifier.verify_token(token)
        except httpx.HTTPError:
            response = JSONResponse(
                {"error": "temporarily_unavailable", "error_description": "could not reach the API to check the token"},
                status_code=503,
            )
            await response(scope, receive, send)
            return
        if verified is None:
            await self._challenge(scope, receive, send, headers, "invalid_token")
            return
        await self.app(scope, receive, send)

    async def _challenge(self, scope: Scope, receive: Receive, send: Send, headers: Headers, error: str | None) -> None:
        metadata = f"{_public_base(headers, scope, self.public_url)}/.well-known/oauth-protected-resource{self.path}"
        challenge = f'Bearer resource_metadata="{metadata}", scope="{OAUTH_SCOPE}"'
        description = "sign in to connect, or send a personal API token as 'Authorization: Bearer <token>'"
        if error is not None:
            # RFC 6750 §3: a request that sent no credentials gets no error code.
            description = "that token is invalid, expired or revoked; sign in again"
            challenge += f', error="{error}", error_description="{description}"'
        response = JSONResponse(
            {"error": error or "invalid_request", "error_description": description},
            status_code=401,
            # Built from the caller's headers unless pinned, so no shared
            # cache may hand it to anybody else.
            headers={"WWW-Authenticate": challenge, "Cache-Control": "no-store"},
        )
        await response(scope, receive, send)


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


#: `http_app`'s "read it from the environment", told apart from an explicit
#: None, which is how the API says its own PUBLIC_URL is unset.
_FROM_ENV: Any = object()


def _env_public_url() -> str | None:
    value = os.environ.get("MEALS_PUBLIC_URL", "").strip()
    return public_origin(value) if value else None


def http_app(
    *, streamable_http_path: str = "/mcp", require_token: bool | None = None, public_url: str | None = _FROM_ENV
) -> ASGIApp:
    """The streamable-HTTP app exactly as it is deployed, in its own container
    (main) or mounted in the API (app/mcp_mount.py). `require_token` defaults
    to MEALS_MCP_OAUTH and `public_url` to MEALS_PUBLIC_URL; the API passes
    its own OAUTH_ENABLED and PUBLIC_URL instead, so the two can never
    disagree inside one process. A malformed MEALS_PUBLIC_URL fails here, at
    startup."""
    global _serving_http
    if public_url is _FROM_ENV:
        public_url = _env_public_url()
    _serving_http = True
    app = mcp.streamable_http_app(streamable_http_path=streamable_http_path, **http_app_settings())
    if require_token is None:
        require_token = _env_flag("MEALS_MCP_OAUTH")
    if require_token:
        return RequireCallerToken(app, ApiTokenVerifier(), streamable_http_path, public_url)
    return app


def main() -> None:
    transport = os.environ.get("MEALS_MCP_TRANSPORT", "stdio")
    if transport == "http":
        import uvicorn

        settings = http_app_settings()
        uvicorn.run(http_app(), host=settings["host"], port=int(os.environ.get("MEALS_MCP_PORT", "8000")))
    else:
        mcp.run()


if __name__ == "__main__":
    main()
