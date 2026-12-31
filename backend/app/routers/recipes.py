import asyncio
import uuid
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import false, nullsfirst, select, true, update
from sqlalchemy.exc import IntegrityError

from app import limits
from app.deps import CurrentUser, DbSession, require_verified_email
from app.models import MealRecipe, Recipe
from app.observability import log_event
from app.routers.skill import base_url
from app.schemas.catalog import (
    IngestIn,
    IngestOut,
    RecipeCreate,
    RecipeOut,
    RecipeSummary,
    RecipeUpdate,
    ReparseIn,
    StepsIn,
)
from app.serializers import recipe_fingerprint, recipe_out, recipe_summary
from app.services import assistant, photos, recipe_parser
from app.services.catalog import (
    create_recipe_from_payload,
    get_recipe,
    parsed_recipe_to_payload,
    set_recipe_ingredients,
    update_recipe_from_payload,
)
from app.services.recipe_parser import NoRecipeFound, RecipeFetchError
from app.services.shopping import resync_meal_contributions

router = APIRouter(prefix="/recipes", tags=["recipes"])


async def _find_by_url(db: DbSession, household_id: uuid.UUID, url: str) -> Recipe | None:
    result = await db.execute(select(Recipe).where(Recipe.household_id == household_id, Recipe.source_url == url))
    return result.scalar_one_or_none()


async def _stored_meanwhile(db: DbSession, household_id: uuid.UUID, url: str | None) -> Recipe | None:
    """After an IntegrityError on insert: the recipe another request stored
    under this URL while this one was working, if that is what happened.

    Two requests for one URL both see it missing, and the unique constraint
    (uq_recipe_household_url) refuses the second insert. That is Q3 working,
    so the second caller gets the first one's recipe rather than a 500."""
    await db.rollback()
    return await _find_by_url(db, household_id, url) if url is not None else None


def _host_of(url: str) -> str | None:
    """The host an ingest event logs, and None for a URL that doesn't parse:
    urlparse raises ValueError on an unclosed IPv6 bracket, and a log field
    must never be what turns a 422 into a 500."""
    try:
        return urlparse(url).hostname
    except ValueError:
        return None


async def _resync_meals_using(db: DbSession, household_id: uuid.UUID, recipe: Recipe) -> None:
    """Re-contribute every meal that holds this recipe, so the active shopping
    list never disagrees with the recipe its lines came from. Call after any
    change to a recipe's ingredients."""
    meal_links = await db.execute(select(MealRecipe).where(MealRecipe.recipe_id == recipe.id))
    for meal_link in meal_links.scalars().all():
        from app.routers.meals import get_meal

        meal = await get_meal(db, household_id, meal_link.meal_id)
        if meal is not None:
            await resync_meal_contributions(db, household_id, meal)


def _ask_assistant_if_wanted(request: Request, db: DbSession, user, recipe: Recipe, before: str | None) -> None:
    """After a write: if what cook mode is made from changed and the household
    asked for it, have its assistant write the steps once the edits stop
    (services/assistant.py). Never on an unverified account, which may not
    make this server reach outward (Q26)."""
    household = user.household
    if not household.assistant_auto_prepare or not assistant.configured(household):
        return
    if user.email_verification_pending:
        return
    fingerprint = recipe_fingerprint(recipe)
    if fingerprint == before:
        return
    assistant.schedule(db.bind, recipe.id, fingerprint, base_url(request))


def _takes_at_most(recipe: Recipe, minutes: int) -> bool:
    """Whether the times a recipe states add up to no more than this. One that
    states neither might take all day, so it is no answer to "something quick"."""
    known = [part for part in (recipe.prep_minutes, recipe.cook_minutes) if part is not None]
    return bool(known) and sum(known) <= minutes


def _sort_order(sort: str) -> tuple:
    """Title is always the tiebreak so ordering is stable across requests."""
    if sort == "most_cooked":
        return (Recipe.times_cooked.desc(), Recipe.title)
    if sort == "least_recently_cooked":
        # Never cooked sorts first: "we've not had this in ages" includes
        # "we've never had this".
        return (nullsfirst(Recipe.last_cooked_at.asc()), Recipe.title)
    return (Recipe.title,)


@router.post("/ingest", response_model=IngestOut)
async def ingest_recipe_url(payload: IngestIn, user: CurrentUser, db: DbSession, request: Request) -> IngestOut:
    """Submit a recipe URL. A URL already in the library returns the cached
    recipe instantly (parse once, reuse forever). New URLs are fetched and
    parsed from their schema.org/Recipe JSON-LD — no LLM involved. Only public
    http(s) pages are fetched: an address that isn't publicly routed (private,
    loopback, link-local, carrier-grade NAT) is refused rather than reached.
    Failure is a 422 either way — the page has no
    usable JSON-LD, or this server couldn't fetch it (bot-blocked, unreachable,
    not public) — and the detail tells the calling AI to read the page itself
    and submit the structured recipe via POST /recipes. An account that has not
    yet confirmed its email address gets a 403 for a URL not already in the
    library, saying how to confirm it."""
    url = payload.url.strip()
    # Read once, up front: the rollback after a lost insert race expires `user`.
    household_id = user.household_id
    # The event logs the host, never the full URL: which *sites* parse, block,
    # or lack JSON-LD is the operational question, and full URLs are what the
    # household is having for dinner.
    host = _host_of(url)
    cached = await _find_by_url(db, household_id, url)
    if cached is not None:
        log_event("recipe.ingested", outcome="cached", host=host, recipe_id=cached.id)
        return IngestOut(recipe=recipe_out(cached), cached=True)

    # A cached URL fetches nothing, so it is open to everyone. A new one makes
    # this server fetch a page of the caller's choosing (Q26).
    require_verified_email(user, "importing a recipe from a URL")
    # The recipe allowance first, even though create_recipe_from_payload checks
    # it again below: a household that could not store the result should hear
    # that before this server spends a page fetch and a month's ingest on
    # something it is going to refuse.
    await limits.enforce(db, user.household, "recipes")
    # Then the ingest itself — charged before the fetch and committed, because
    # the bandwidth is spent whether or not the page turns out to be readable
    # (see limits.reserve_ingest). A cached URL never reaches here, which is why
    # the allowance can be as small as it is.
    await limits.reserve_ingest(db, user.household)
    # Nothing is staged, so this only hands the pooled connection back: a page
    # is allowed its whole fetch timeout, and a handful of slow ones must not
    # hold the pool for everybody else meanwhile.
    await db.commit()

    try:
        html = await recipe_parser.fetch_page(url)
    except RecipeFetchError as exc:
        # 422, not 502: proxies in front of a deployment (Cloudflare) replace
        # origin 5xx bodies with their own error page, which would strip the
        # read-the-page-yourself guidance — and that guidance is the product.
        log_event("recipe.ingested", outcome="fetch_failed", host=host)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        # Off the event loop: parsing is CPU work on markup somebody else
        # chose, and this process has one loop for every household.
        parsed = await asyncio.to_thread(recipe_parser.extract_recipe, html, url)
        recipe_payload = parsed_recipe_to_payload(parsed)
    except NoRecipeFound as exc:
        log_event("recipe.ingested", outcome="no_jsonld", host=host)
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        recipe = await create_recipe_from_payload(db, household_id, user.id, recipe_payload)
        recipe.parse_source = "jsonld"
        await db.commit()
    except IntegrityError:
        cached = await _stored_meanwhile(db, household_id, url)
        if cached is None:
            raise
        log_event("recipe.ingested", outcome="cached", host=host, recipe_id=cached.id)
        return IngestOut(recipe=recipe_out(cached), cached=True)
    log_event("recipe.ingested", outcome="parsed", host=host, recipe_id=recipe.id)
    fresh = await get_recipe(db, household_id, recipe.id)
    assert fresh is not None
    _ask_assistant_if_wanted(request, db, user, fresh, None)
    return IngestOut(recipe=recipe_out(fresh), cached=False)


@router.post("", response_model=RecipeOut, status_code=status.HTTP_201_CREATED)
async def create_recipe(
    payload: RecipeCreate, user: CurrentUser, db: DbSession, response: Response, request: Request
) -> RecipeOut:
    """Create a recipe: manual entry (no URL) or a structured recipe an AI
    parsed from a page (set parse_source='ai' and include source_url).
    Submitting a source_url that already exists returns the stored recipe
    unchanged with 200 — retries never duplicate, and human edits are never
    clobbered."""
    household_id = user.household_id  # read before a rollback can expire `user`
    if payload.source_url is not None:
        existing = await _find_by_url(db, household_id, payload.source_url)
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return recipe_out(existing)
    try:
        recipe = await create_recipe_from_payload(db, household_id, user.id, payload)
        await db.commit()
    except IntegrityError:
        existing = await _stored_meanwhile(db, household_id, payload.source_url)
        if existing is None:
            raise
        response.status_code = status.HTTP_200_OK
        return recipe_out(existing)
    if payload.parse_source == "ai" and payload.source_url is not None:
        # The other half of the ingest funnel: /recipes/ingest 422'd on this
        # page and an AI read it itself, as the error told it to.
        log_event("recipe.ingested", outcome="ai_parsed", host=_host_of(payload.source_url), recipe_id=recipe.id)
    fresh = await get_recipe(db, household_id, recipe.id)
    assert fresh is not None
    _ask_assistant_if_wanted(request, db, user, fresh, None)
    return recipe_out(fresh)


@router.get("", response_model=list[RecipeSummary])
async def list_recipes(
    user: CurrentUser,
    db: DbSession,
    search: str | None = Query(default=None, max_length=300),
    tag: str | None = Query(default=None, max_length=50),
    max_total_minutes: int | None = Query(
        default=None, ge=1, description="prep plus cook time; a recipe that states neither is left out"
    ),
    sort: Literal["title", "most_cooked", "least_recently_cooked"] = Query(
        default="title",
        description=(
            "title (default), most_cooked ('our regulars'), or least_recently_cooked "
            "('what haven't we had in ages' — never-cooked recipes come first)"
        ),
    ),
) -> list[RecipeSummary]:
    query = select(Recipe).where(Recipe.household_id == user.household_id).order_by(*_sort_order(sort))
    if search:
        query = query.where(Recipe.title.icontains(search, autoescape=True))
    result = await db.execute(query)
    recipes = list(result.scalars())
    if tag:
        recipes = [r for r in recipes if any(t.lower() == tag.lower() for t in (r.tags or []))]
    if max_total_minutes is not None:
        recipes = [r for r in recipes if _takes_at_most(r, max_total_minutes)]
    return [recipe_summary(recipe) for recipe in recipes]


@router.get("/{recipe_id}", response_model=RecipeOut)
async def get_recipe_detail(recipe_id: uuid.UUID, user: CurrentUser, db: DbSession) -> RecipeOut:
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    return recipe_out(recipe)


@router.patch("/{recipe_id}", response_model=RecipeOut)
async def update_recipe(
    recipe_id: uuid.UUID, payload: RecipeUpdate, user: CurrentUser, db: DbSession, request: Request
) -> RecipeOut:
    """Correct a parsed recipe. Edits mark the recipe as human-edited so
    nothing automated overwrites them. If the recipe is part of a meal on an
    active plan, the shopping list is re-synced to the new ingredients.
    Changing the method or the ingredients makes any cook-mode steps an
    assistant wrote outdated (see PUT /recipes/{id}/steps). Setting a
    different `image_url`, or null, on a recipe whose photo was uploaded here
    (`image_uploaded: true`) deletes that upload."""
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    before = recipe_fingerprint(recipe)

    updates = payload.model_dump(exclude_unset=True, exclude={"ingredients"})
    if "image_url" in updates and recipe.image_uploaded and updates["image_url"] != recipe.image_url:
        # One recipe has one picture (Q32): another URL, or none, replaces an
        # uploaded photo, and a photo nothing points at is only taking space.
        await photos.forget_upload(db, recipe.id)
    for field, value in updates.items():
        # A null clears what may be empty (the photo, the method) and leaves
        # alone what may not (the title, the tags), as every other PATCH here
        # does. Written through, it was a NOT NULL violation and a 500.
        if value is None and not Recipe.__table__.c[field].nullable:
            continue
        setattr(recipe, field, value)
    ingredients_changed = payload.ingredients is not None
    if payload.ingredients is not None:
        await set_recipe_ingredients(db, recipe, payload.ingredients)
    recipe.edited = True
    await db.flush()

    if ingredients_changed:
        await _resync_meals_using(db, user.household_id, recipe)
    await db.commit()
    fresh = await get_recipe(db, user.household_id, recipe.id)
    assert fresh is not None
    _ask_assistant_if_wanted(request, db, user, fresh, before)
    return recipe_out(fresh)


def _edited_here(recipe: Recipe) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail=(
            f"'{recipe.title}' has been edited here, and re-parsing would replace those corrections "
            "with whatever the page says now. Confirm with the household first, then send "
            '{"force": true} to re-parse anyway.'
        ),
    )


@router.post("/{recipe_id}/reparse", response_model=RecipeOut)
async def reparse_recipe(
    recipe_id: uuid.UUID, payload: ReparseIn, user: CurrentUser, db: DbSession, request: Request
) -> RecipeOut:
    """Re-read this recipe from its `source_url` and replace what the page
    says: title, servings, times, image, instructions, tags and ingredients.

    Parse once, reuse forever (Q3) is the default because pages rarely change
    and re-fetching every time would be slow and rude. This is the exception,
    for when the source has actually been corrected — so it is never automatic,
    only something you ask for.

    The recipe keeps its id, so every meal and shopping-list line pointing at
    it still does, and any meal on the active plan re-syncs to the new
    ingredients. It also keeps its `source_url` and its cooked history, and
    your ingredients keep their aisles, staple flags and value tiers — that
    curation lives on the ingredient, not on the recipe line.

    **A recipe you have edited here is refused with a 409**, because the page
    would silently overwrite your corrections. That includes an edit saved
    while the page was being read. Send `{"force": true}` to
    re-parse it anyway; it then counts as a clean parse again, not an edited
    recipe. Failures leave the stored recipe exactly as it was, and read like
    ingestion's: a 422 telling you to read the page yourself and
    `PATCH /recipes/{id}` if this server can't."""
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    if not recipe.source_url:
        raise HTTPException(
            status_code=422,
            detail=(
                f"'{recipe.title}' has no source_url, so there is no page to re-read — it was entered "
                "by hand or submitted without one. Edit it with PATCH /recipes/{recipe_id} instead."
            ),
        )
    if recipe.edited and not payload.force:
        raise _edited_here(recipe)

    require_verified_email(user, "re-reading a recipe from its URL")
    host = _host_of(recipe.source_url)
    # A re-parse is the same outbound fetch as an ingest, so it costs the same
    # allowance. Metering only /recipes/ingest would leave the limit one POST
    # away from being bypassed: store any URL as a recipe, then re-parse it.
    await limits.reserve_ingest(db, user.household)
    # As for an ingest: nothing is staged, so this only gives the pooled
    # connection back for as long as the page takes.
    await db.commit()

    # Nothing is written until the parse succeeds, so a page that has gone
    # away or lost its JSON-LD leaves the stored recipe exactly as it was.
    try:
        html = await recipe_parser.fetch_page(recipe.source_url)
    except RecipeFetchError as exc:
        log_event("recipe.reparsed", outcome="fetch_failed", host=host, recipe_id=recipe.id)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        parsed = await asyncio.to_thread(recipe_parser.extract_recipe, html, recipe.source_url)
        recipe_payload = parsed_recipe_to_payload(parsed)
    except NoRecipeFound as exc:
        log_event("recipe.reparsed", outcome="no_jsonld", host=host, recipe_id=recipe.id)
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # The page took as long as it took, so what was read before the fetch says
    # nothing about the recipe now (#321). One conditional UPDATE decides, and
    # holds the row until the commit, so an edit is either seen here or lands on
    # top of the page. The stored recipe is the page again, so it stops being
    # "edited here": whatever edits there were are what force: true discards.
    claimed = await db.execute(
        update(Recipe)
        .where(
            Recipe.id == recipe_id,
            Recipe.household_id == user.household_id,
            true() if payload.force else Recipe.edited == false(),
        )
        .values(parse_source="jsonld", edited=False)
        .execution_options(synchronize_session=False)
    )
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(
            status_code=404,
            detail="this recipe was deleted while its page was being read; browse the library via GET /recipes",
        )
    if claimed.rowcount == 0:
        raise _edited_here(recipe)
    before = recipe_fingerprint(recipe)
    await update_recipe_from_payload(db, recipe, recipe_payload)
    await _resync_meals_using(db, user.household_id, recipe)
    await db.commit()
    log_event("recipe.reparsed", outcome="parsed", host=host, recipe_id=recipe.id)
    fresh = await get_recipe(db, user.household_id, recipe.id)
    assert fresh is not None
    _ask_assistant_if_wanted(request, db, user, fresh, before)
    return recipe_out(fresh)


@router.put("/{recipe_id}/steps", response_model=RecipeOut)
async def write_recipe_steps(recipe_id: uuid.UUID, payload: StepsIn, user: CurrentUser, db: DbSession) -> RecipeOut:
    """Write this recipe's cook-mode steps: the method split into steps, each
    with the ingredients it uses and how much of each *that step* needs.

    Without this the server matches ingredient names in the method's text
    (`steps_source: "matched"`), which cannot split an amount and misses
    "the remaining sauce ingredients". This is what an assistant adds:
    `{"fingerprint": <steps_fingerprint from GET /recipes/{id}>, "steps":
    [{"text": "Melt half the butter and soften the onion.", "section": null,
    "ingredients": [{"ingredient_id": <from the recipe's ingredients>,
    "amount": "25 g"}]}]}`. Keep the recipe's own wording (you may split a long
    step or join two short ones), list every ingredient a step touches, and
    give `amount` only when the step uses part of a line or when it is
    the first step using it, leaving it null for "return the chicken".

    The fingerprint is the method and ingredients you read: if the recipe has
    been edited since, this is a 409 telling you to read it again. Writing
    steps changes nothing else about the recipe and does not mark it edited.
    They last until the method or the ingredients change, after which the
    recipe reports `steps_outdated: true` and matched steps until you write
    them again."""
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    current = recipe_fingerprint(recipe)
    if payload.fingerprint != current:
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{recipe.title}' has changed since you read it, so these steps may describe a method or "
                f"ingredients it no longer has. GET /recipes/{recipe.id} again and write the steps against "
                f"its new steps_fingerprint ({current})."
            ),
        )
    known = {link.ingredient_id: link.ingredient.name for link in recipe.ingredient_links}
    unknown = sorted(
        {str(entry.ingredient_id) for step in payload.steps for entry in step.ingredients} - {str(i) for i in known}
    )
    if unknown:
        listing = "; ".join(f"{name} = {ingredient_id}" for ingredient_id, name in known.items())
        raise HTTPException(
            status_code=422,
            detail=(
                f"{', '.join(unknown)} is not an ingredient of '{recipe.title}'. Use the ingredient_id of one of "
                f"its lines: {listing or 'it has none'}. To add an ingredient, PATCH the recipe first."
            ),
        )
    recipe.cook_steps = [
        {
            "text": step.text.strip(),
            "section": (step.section or "").strip() or None,
            "ingredients": [
                {"ingredient_id": str(entry.ingredient_id), "amount": (entry.amount or "").strip() or None}
                for entry in step.ingredients
            ],
        }
        for step in payload.steps
    ]
    recipe.cook_steps_fingerprint = current
    await db.commit()
    log_event("recipe.steps_written", recipe_id=recipe.id, steps=len(payload.steps))
    fresh = await get_recipe(db, user.household_id, recipe.id)
    assert fresh is not None
    return recipe_out(fresh)


@router.delete("/{recipe_id}/steps", response_model=RecipeOut)
async def clear_recipe_steps(recipe_id: uuid.UUID, user: CurrentUser, db: DbSession) -> RecipeOut:
    """Forget the steps an assistant wrote, so cook mode goes back to the
    matched ones. Nothing else about the recipe changes."""
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    recipe.cook_steps = None
    recipe.cook_steps_fingerprint = None
    await db.commit()
    fresh = await get_recipe(db, user.household_id, recipe.id)
    assert fresh is not None
    return recipe_out(fresh)


@router.post("/{recipe_id}/steps/ask", response_model=RecipeOut)
async def ask_assistant_for_steps(
    recipe_id: uuid.UUID, user: CurrentUser, db: DbSession, request: Request
) -> RecipeOut:
    """Ask the household's own assistant to write this recipe's cook-mode
    steps, through the webhook in Settings → Your assistant. It answers by
    calling PUT /recipes/{id}/steps itself, usually within a minute; until
    then the recipe shows `steps_requested_at`. A 409 means no assistant is
    set up (paste the prompt into one instead), and asking twice in a row
    sends one message."""
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    require_verified_email(user, "asking your assistant")
    try:
        await assistant.request_now(db, user.household, recipe, recipe_fingerprint(recipe), base_url(request))
    except assistant.AssistantError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    fresh = await get_recipe(db, user.household_id, recipe.id)
    assert fresh is not None
    await db.refresh(fresh)
    return recipe_out(fresh)


@router.delete("/{recipe_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_recipe(recipe_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    recipe = await get_recipe(db, user.household_id, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe not found; browse the library via GET /recipes")
    used_by = await db.execute(select(MealRecipe).where(MealRecipe.recipe_id == recipe.id))
    if used_by.first() is not None:
        raise HTTPException(
            status_code=409,
            detail="recipe is used by one or more meals; remove it from those meals first (PATCH /meals/{id})",
        )
    # The photo would go by the foreign key's cascade; said out loud anyway,
    # as everything else that leaves with a recipe is (Q20).
    await photos.forget_upload(db, recipe.id)
    await db.delete(recipe)
    await db.commit()
