"""Shopping-list domain logic (guiding principle 3: the list knows *why*).

Every line links back to the meal(s)/recipe(s) that need it via
ListItemSource rows; ad-hoc rows are flagged as such. Adding a meal to the
plan merges its contributions into existing lines (decision Q2, as amended by
Q28): a share is first put in the unit its food is bought in when the food's
density is known (salt in ml becomes salt in g), lines then merge on an exact
canonical unit, and a share with no amount ("salt to taste") joins whatever
line the food already has rather than starting its own. Removing the meal decrements exactly what it added and
never touches ad-hoc contributions; editing it re-syncs by difference, so a
line keeps its id for as long as anything needs it.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import insert_if_absent
from app.models import Ingredient, ListItem, ListItemSource, Meal, PlanMeal, ShoppingList
from app.schemas.shopping import AdhocItemIn
from app.services.catalog import get_or_create_ingredient
from app.services.densities import to_bought_unit

Contribution = tuple[uuid.UUID, float | None, str | None, uuid.UUID | None]  # ingredient, quantity, unit, recipe
Key = tuple[uuid.UUID, str | None]  # (ingredient, unit): a line's identity on one list
Share = tuple[uuid.UUID | None, float | None]  # (recipe, quantity): one contribution to a line

#: Float dust left by netting one amount against another. A share smaller
#: than this is nothing to buy.
_NOTHING = 1e-6


async def get_active_list(db: AsyncSession, household_id: uuid.UUID) -> ShoppingList:
    """The household's live list, made if it has none. `uq_shopping_lists_one_active`
    is what keeps it to one: two requests that both find none make one between them."""
    live = select(ShoppingList).where(ShoppingList.household_id == household_id, ShoppingList.status == "active")
    shopping_list = (await db.execute(live)).scalar_one_or_none()
    if shopping_list is None:
        await insert_if_absent(db, ShoppingList, household_id=household_id)
        shopping_list = (await db.execute(live)).scalar_one()
    return shopping_list


def _meal_contributions(meal: Meal) -> list[Contribution]:
    """Flatten a meal into (ingredient_id, quantity, unit, recipe_id) rows —
    every recipe line plus every loose ingredient.

    Recipe lines are multiplied by their link's scale (Q18); loose ingredients
    are already stated as the absolute amount the meal needs, so they aren't.
    The exact float is what gets stored — rounding a half tin up here would
    make two meals each needing half a tin buy two.

    Each share is in the unit its food is bought in where that is known (Q28),
    so the salt in grams and the salt in spoons land on one line."""
    contributions = []
    for recipe_link in meal.recipe_links:
        for line in recipe_link.recipe.ingredient_links:
            quantity = None if line.quantity is None else line.quantity * recipe_link.scale
            quantity, unit = to_bought_unit(line.ingredient.name, quantity, line.unit)
            contributions.append((line.ingredient_id, quantity, unit, recipe_link.recipe_id))
    for loose in meal.ingredient_links:
        quantity, unit = to_bought_unit(loose.ingredient.name, loose.quantity, loose.unit)
        contributions.append((loose.ingredient_id, quantity, unit, None))
    return contributions


async def _find_item(
    db: AsyncSession, list_id: uuid.UUID, ingredient_id: uuid.UUID, unit: str | None
) -> ListItem | None:
    """The line a share in `unit` lands on, if the list has one (Q28).

    The same unit first. A share with no unit has no amount to add, so it joins
    whatever line the food has. A share with an amount takes over a line that
    has none ("salt" becomes "salt 9 g") rather than sitting beside it."""
    result = await db.execute(
        select(ListItem)
        .where(ListItem.list_id == list_id, ListItem.ingredient_id == ingredient_id)
        .order_by(ListItem.created_at)
    )
    lines = result.scalars().all()
    if (same := next((line for line in lines if line.unit == unit), None)) is not None:
        return same
    if unit is None:
        return lines[0] if lines else None
    amountless = next((line for line in lines if line.unit is None), None)
    if amountless is not None:
        amountless.unit = unit
    return amountless


def _settle_unit(item: ListItem) -> None:
    """A line left holding only amount-less shares has no unit to show or to
    merge on, so it goes back to having none, ready to be taken over again."""
    if item.unit is not None and item.sources and all(source.quantity is None for source in item.sources):
        item.unit = None


async def add_meal_contributions(
    db: AsyncSession, shopping_list: ShoppingList, plan_meal: PlanMeal, meal: Meal
) -> None:
    for ingredient_id, quantity, unit, recipe_id in _meal_contributions(meal):
        item = await _find_item(db, shopping_list.id, ingredient_id, unit)
        if item is None:
            item = ListItem(list_id=shopping_list.id, ingredient_id=ingredient_id, unit=unit)
            db.add(item)
            await db.flush()
        elif item.checked:
            # A fresh need arrived for something already ticked off — surface it again.
            item.checked = False
        db.add(
            ListItemSource(
                item_id=item.id, plan_meal_id=plan_meal.id, meal_name=meal.name, recipe_id=recipe_id, quantity=quantity
            )
        )
    await db.flush()


async def remove_meal_contributions(db: AsyncSession, shopping_list: ShoppingList, plan_meal_id: uuid.UUID) -> None:
    """Delete this plan-meal's contributions from the active list, dropping
    lines that end up with no remaining contribution. Ad-hoc contributions
    (and anything on archived lists) are untouched."""
    result = await db.execute(
        select(ListItem)
        .join(ListItemSource, ListItemSource.item_id == ListItem.id)
        .where(ListItem.list_id == shopping_list.id, ListItemSource.plan_meal_id == plan_meal_id)
        .distinct()
        # refresh possibly-stale source collections so orphan removal sees the truth
        .execution_options(populate_existing=True)
    )
    for item in result.scalars().all():
        item.sources[:] = [s for s in item.sources if s.plan_meal_id != plan_meal_id]
        if not item.sources:
            await db.delete(item)
        else:
            _settle_unit(item)
    await db.flush()


async def find_replayed_add(db: AsyncSession, household_id: uuid.UUID, client_id: uuid.UUID) -> ListItem | None:
    """The line an ad-hoc add with this client id already landed on, whichever
    of the household's lists that line is on now.

    Not only the active one: a phone that lost the answer and syncs after
    somebody finished the shop is replaying an add that was made, and shopped
    for or dropped, with the list it was on (#323). A line "Finish shop" carried
    over took its contributions along, so it is found where it is. Should the
    id be on two lists, as this once allowed, the live one is the answer."""
    result = await db.execute(
        select(ListItem)
        .join(ListItemSource, ListItemSource.item_id == ListItem.id)
        .join(ShoppingList, ListItem.list_id == ShoppingList.id)
        .where(ShoppingList.household_id == household_id, ListItemSource.client_key == str(client_id))
        .order_by(case((ShoppingList.status == "active", 0), else_=1), ShoppingList.created_at.desc())
    )
    return result.scalars().first()


async def add_adhoc_item(
    db: AsyncSession, household_id: uuid.UUID, shopping_list: ShoppingList, payload: AdhocItemIn
) -> tuple[ListItem, bool]:
    """Add an ad-hoc item (milk, bin bags). Returns (item, created_new_source).

    Idempotent when the client supplies an id: replaying the same request
    finds the recorded client key and changes nothing, even once the list it
    was added to has been archived.
    """
    if payload.id is not None:
        replayed = await find_replayed_add(db, household_id, payload.id)
        if replayed is not None:
            return replayed, False

    # Never limited, in any tier. `/shopping-list*` is exempt from every billing
    # block exactly as it is exempt from the client gate (planning/08-freemium.md
    # §5): this is the endpoint the offline queue drains through, and iOS drops
    # any op the server refuses, so a cap here would destroy what someone typed
    # in a supermarket rather than reduce their features (Q11).
    ingredient = await get_or_create_ingredient(db, household_id, payload.name, count_against_limits=False)
    quantity, unit = to_bought_unit(ingredient.name, payload.quantity, payload.unit)
    item = await _find_item(db, shopping_list.id, ingredient.id, unit)
    if item is None:
        # Honour the client-generated id (offline-first sync) unless it is
        # already taken, e.g. by an item on an archived list.
        reuse_id = payload.id is not None and await db.get(ListItem, payload.id) is None
        item = ListItem(
            list_id=shopping_list.id,
            ingredient_id=ingredient.id,
            unit=unit,
            **({"id": payload.id} if reuse_id else {}),
        )
        db.add(item)
        await db.flush()
    # Typing it in says "I need this", which outranks whatever was hiding the
    # line: a tick, an "already have it", or being a staple nobody marked as low.
    item.checked = False
    item.excluded = False
    if ingredient.is_staple:
        item.staple_needed = True
    # The contribution's own id follows from the client's, so two copies of one
    # request in flight together cannot both be stored: the second is refused by
    # the primary key, and the router answers it as the replay it is.
    db.add(
        ListItemSource(
            id=uuid.uuid5(household_id, str(payload.id)) if payload.id is not None else uuid.uuid4(),
            item_id=item.id,
            ad_hoc=True,
            quantity=quantity,
            client_key=str(payload.id) if payload.id is not None else None,
        )
    )
    await db.flush()
    return item, True


def needed_by_a_plan(item: ListItem) -> bool:
    """Whether a meal still on a plan contributes to this line, which is the one
    thing that stops it being deleted by hand. A contribution whose plan-meal
    has since gone (an archived list's history) holds it no more than an
    ad-hoc one does."""
    return any(source.plan_meal_id is not None for source in item.sources)


async def archive_and_replace(db: AsyncSession, shopping_list: ShoppingList) -> tuple[ShoppingList, bool]:
    """Archive this list and start a fresh one. Returns the household's live
    list, and whether it was this call that finished the old one.

    Two phones pressing "Finish shop" together finish one shop: the second
    finds the list archived already and gets the list the first one started,
    rather than archiving that too."""
    from app.models.users import utcnow

    finished = await db.execute(
        update(ShoppingList)
        .where(ShoppingList.id == shopping_list.id, ShoppingList.status == "active")
        .values(status="archived", archived_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    return await get_active_list(db, shopping_list.household_id), finished.rowcount == 1


async def clear_basket(db: AsyncSession, shopping_list: ShoppingList) -> tuple[ShoppingList, int]:
    """Archive the list, but carry what the shop didn't get onto the fresh one.
    Returns the new list and how many lines came with it.

    What comes along is what the list shows by default and nobody ticked. An
    "already have it" line stays behind: it isn't needed, and carried over it
    would quietly hide the next meal's need for the same food. So does a staple
    nobody marked as low, which is the staples check retiring with the shop.

    Lines are moved, not copied. A line keeps its id, so a tick another phone
    queued against it still lands (Q11), and keeps its sources, so taking the
    meal off the plan still takes it off. Staying off the archived list is also
    what keeps it from counting as bought when a meal is edited later.

    One UPDATE rather than a read and a write per line, so a tick landing at
    the same moment is either in the basket or not, never lost in between."""
    fresh, finished = await archive_and_replace(db, shopping_list)
    if not finished:
        # Another phone got there first; what it kept is what was kept.
        kept = await db.execute(select(func.count(ListItem.id)).where(ListItem.list_id == fresh.id))
        return fresh, kept.scalar_one()
    staples = select(Ingredient.id).where(
        Ingredient.household_id == shopping_list.household_id, Ingredient.is_staple.is_(True)
    )
    moved = await db.execute(
        update(ListItem)
        .where(
            ListItem.list_id == shopping_list.id,
            ListItem.checked.is_(False),
            ListItem.excluded.is_(False),
            or_(ListItem.staple_needed.is_(True), ListItem.ingredient_id.not_in(staples)),
        )
        .values(list_id=fresh.id)
        .execution_options(synchronize_session=False)
    )
    return fresh, moved.rowcount


def _by_line(contributions: list[Contribution]) -> dict[Key, list[Share]]:
    """A meal's contributions grouped by the line each lands on, in recipe order."""
    lines: dict[Key, list[Share]] = {}
    for ingredient_id, quantity, unit, recipe_id in contributions:
        lines.setdefault((ingredient_id, unit), []).append((recipe_id, quantity))
    return lines


def _total(quantities: Iterable[float | None]) -> float | None:
    """Shares added up as the line shows them (ListItem.quantity's rule): None
    when none of them states an amount."""
    amounts = [quantity for quantity in quantities if quantity is not None]
    return round(sum(amounts), 3) if amounts else None


def _still_to_buy(wanted: list[Share], bought: list[Share]) -> list[Share]:
    """The part of one line's need that its archived lists don't already hold.

    Netted per line, not per recipe: each share draws first on what was bought
    for its own recipe and then on whatever else this meal bought for the line,
    so swapping cottage pie for shepherd's pie after the shop doesn't send
    anyone back for the onion. A share with no amount ("salt to taste") is
    bought if anything on the line was."""
    if not bought:
        return wanted
    left: defaultdict[uuid.UUID | None, float] = defaultdict(float)
    for recipe_id, quantity in bought:
        left[recipe_id] += quantity or 0
    owed: list[tuple[uuid.UUID | None, float]] = []
    for recipe_id, quantity in wanted:
        if quantity is None:
            continue  # bought, because something on this line was
        drawn = min(quantity, left[recipe_id])
        left[recipe_id] -= drawn
        owed.append((recipe_id, quantity - drawn))
    pool = sum(left.values())
    still: list[Share] = []
    for recipe_id, amount in owed:
        drawn = min(amount, pool)
        pool -= drawn
        if amount - drawn > _NOTHING:
            still.append((recipe_id, amount - drawn))
    return still


async def resync_meal_contributions(db: AsyncSession, household_id: uuid.UUID, meal: Meal) -> None:
    """After a meal's (or one of its recipes') composition changes, bring its
    contributions on the active list into line, for every active plan it is in.

    A diff, never a rebuild: this meal's shares of each line are updated in
    place, added or removed, and a line goes only once nothing needs it. So a
    line keeps its id, and a tick the phone queued offline against that id
    still lands (Q11) rather than meeting a 404 and being dropped. A line whose
    need from this meal is unchanged keeps the state the shopper gave it:
    adding garlic bread must not quietly un-tick the mince already in the
    trolley. A changed need comes back unticked, which is the point of
    re-surfacing it, and keeps "already have it" and a staple's "I'm low",
    exactly as a fresh need from another meal does.

    What an archived list holds was bought ("Finish shop" archives the list
    while the plan runs on), so only what is still to buy lands on the active
    list: an edit after the shop adds the difference, not the whole meal."""
    from app.models import Plan

    active_list = await get_active_list(db, household_id)
    wanted = _by_line(_meal_contributions(meal))
    result = await db.execute(
        select(PlanMeal)
        .join(Plan, PlanMeal.plan_id == Plan.id)
        .where(PlanMeal.meal_id == meal.id, Plan.status == "active", Plan.household_id == household_id)
    )
    for plan_meal in result.scalars().all():
        await _resync_plan_meal(db, household_id, active_list, plan_meal, meal, wanted)


async def _resync_plan_meal(
    db: AsyncSession,
    household_id: uuid.UUID,
    active_list: ShoppingList,
    plan_meal: PlanMeal,
    meal: Meal,
    wanted: dict[Key, list[Share]],
) -> None:
    result = await db.execute(
        select(ListItem, ListItemSource, ShoppingList.status)
        .join(ListItemSource, ListItemSource.item_id == ListItem.id)
        .join(ShoppingList, ListItem.list_id == ShoppingList.id)
        .where(ListItemSource.plan_meal_id == plan_meal.id, ShoppingList.household_id == household_id)
        # refresh possibly-stale source collections so a line left empty is seen to be
        .execution_options(populate_existing=True)
    )
    # Each share is kept with the line holding it rather than looked up by key:
    # nothing stops two racing ad-hoc adds from making the same line twice.
    held: dict[Key, list[tuple[ListItem, ListItemSource]]] = {}
    bought: dict[Key, list[Share]] = {}
    # A share is keyed as it is wanted: an amount-less one by no unit, whatever
    # line it joined, and a bought one in the unit its food is bought in now.
    for item, source, list_status in result.all():
        if item.list_id == active_list.id:
            unit = None if source.quantity is None else item.unit
            held.setdefault((item.ingredient_id, unit), []).append((item, source))
        elif list_status == "archived":
            quantity, unit = to_bought_unit(item.ingredient.name, source.quantity, item.unit)
            bought.setdefault((item.ingredient_id, None if quantity is None else unit), []).append(
                (source.recipe_id, quantity)
            )

    for key in [*wanted, *(key for key in held if key not in wanted)]:
        shares = _still_to_buy(wanted.get(key, []), bought.get(key, []))
        old = held.get(key, [])
        if not shares and not old:
            continue
        before = _total(source.quantity for _, source in old)
        item = old[0][0] if old else await _find_item(db, active_list.id, *key)
        if item is None:
            item = ListItem(list_id=active_list.id, ingredient_id=key[0], unit=key[1], sources=[])
            db.add(item)

        unmatched = list(old)
        for recipe_id, quantity in shares:
            match = next((pair for pair in unmatched if pair[1].recipe_id == recipe_id), None)
            if match is None:
                item.sources.append(
                    ListItemSource(
                        plan_meal_id=plan_meal.id, meal_name=meal.name, recipe_id=recipe_id, quantity=quantity
                    )
                )
            else:
                unmatched.remove(match)
                match[1].quantity = quantity
        for line, source in unmatched:
            line.sources.remove(source)

        if shares and (not old or _total(quantity for _, quantity in shares) != before):
            item.checked = False
        for touched in dict.fromkeys([item, *(line for line, _ in old)]):
            if not touched.sources:
                await db.delete(touched)
            else:
                _settle_unit(touched)
    await db.flush()


async def get_list_full(db: AsyncSession, list_id: uuid.UUID) -> ShoppingList:
    """Re-fetch a list for serialization. populate_existing refreshes any
    instances already in the session so post-mutation reads are never stale."""
    result = await db.execute(
        select(ShoppingList).where(ShoppingList.id == list_id).execution_options(populate_existing=True)
    )
    return result.scalar_one()


async def resync_active_list(db: AsyncSession, household_id: uuid.UUID) -> tuple[int, int]:
    """Bring a household's live list up to the rules it would be built by now,
    for an operator after the rules change (Q28). Returns its line count
    before and after.

    Every meal on an active plan is re-synced, which moves each share to the
    line it would land on today. A line holding only amount-less shares stays
    where it is in a re-sync, so those are then folded into the food's line
    with an amount, shop state combined as `ingredient_merge` combines it."""
    from app.models import Plan

    active_list = await get_active_list(db, household_id)
    before = len((await get_list_full(db, active_list.id)).items)
    # DISTINCT over ids only: Postgres can't compare the json `slots` column,
    # so DISTINCT over whole meal rows fails there (SQLite doesn't mind).
    result = await db.execute(
        select(PlanMeal.meal_id)
        .join(Plan, PlanMeal.plan_id == Plan.id)
        .where(Plan.household_id == household_id, Plan.status == "active")
        .distinct()
    )
    for meal_id in result.scalars().all():
        meal = await db.get(Meal, meal_id)
        if meal is not None:
            await resync_meal_contributions(db, household_id, meal)

    shopping_list = await get_list_full(db, active_list.id)
    by_food: defaultdict[uuid.UUID, list[ListItem]] = defaultdict(list)
    for item in sorted(shopping_list.items, key=lambda item: item.created_at):
        by_food[item.ingredient_id].append(item)
    for lines in by_food.values():
        target = next((line for line in lines if line.unit is not None), None)
        if target is None:
            continue
        for line in lines:
            if line.unit is not None or line is target:
                continue
            target.checked = target.checked and line.checked
            target.excluded = target.excluded and line.excluded
            target.staple_needed = target.staple_needed or line.staple_needed
            for source in list(line.sources):
                line.sources.remove(source)
                target.sources.append(source)
            await db.delete(line)
    await db.flush()
    return before, len((await get_list_full(db, active_list.id)).items)
