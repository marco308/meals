"""Account deletion (Q20) and moving between households (Q23).

Deleting a person is easy. Deciding what happens to the food is not: a household
is shared, so one member leaving must not take the other's recipes with them —
and the last member leaving must not leave an orphaned library nobody can ever
reach again.

Leaving, being removed and joining somewhere else are all the same write with
different callers: move the user's `household_id`, then collect the household
behind them if nobody is left in it. The permission rules that decide *who* may
ask for each of those live in the router; what is here is what the answer costs.
"""

import uuid

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AuthToken,
    CookedEvent,
    FreezerItem,
    Household,
    HouseholdInvite,
    Ingredient,
    Meal,
    OAuthGrant,
    OidcFlow,
    Plan,
    Recipe,
    RecipePhoto,
    ShoppingList,
    Supermarket,
    User,
    UserIdentity,
)
from app.observability import log_event


async def household_user_count(db: AsyncSession, household_id: uuid.UUID) -> int:
    result = await db.execute(select(func.count()).select_from(User).where(User.household_id == household_id))
    return int(result.scalar_one())


async def household_members(db: AsyncSession, household_id: uuid.UUID) -> list[User]:
    """Everyone in a household, longest-standing first. That order is not
    cosmetic: it is also the order the lead falls to if a lead deletes their
    account (Q23)."""
    result = await db.execute(select(User).where(User.household_id == household_id).order_by(User.created_at, User.id))
    return list(result.scalars())


async def next_lead(db: AsyncSession, household_id: uuid.UUID, *, excluding: uuid.UUID) -> uuid.UUID | None:
    """Who leads a household once `excluding` is out of it, or None if nobody is
    left. The longest-standing remaining member: the household's oldest
    relationship, and the one answer nobody has to be asked for — which matters
    because this is only reached when the lead has already gone (`delete_user`).
    A lead who is still here hands over instead."""
    result = await db.execute(
        select(User.id)
        .where(User.household_id == household_id, User.id != excluding)
        .order_by(User.created_at, User.id)
        .limit(1)
    )
    return result.scalar_one_or_none()


async def household_has_content(db: AsyncSession, household_id: uuid.UUID) -> bool:
    """Whether a household holds anything a person would miss.

    Used to decide when leaving it needs confirming. A household that has only
    ever been registered into holds nothing, and making that person type a
    confirmation flag to accept an invite would be ceremony about deleting
    nothing at all.
    """
    for model in (Recipe, Meal, Plan, ShoppingList, Ingredient, Supermarket, CookedEvent, FreezerItem):
        # One row is the whole question, so stop at one rather than counting a
        # library that could be thousands of rows deep.
        result = await db.execute(select(model.id).where(model.household_id == household_id).limit(1))
        if result.scalar_one_or_none() is not None:
            return True
    return False


async def leads_alongside_others(db: AsyncSession, user: User) -> bool:
    """Whether this person leads a household that other people are still in.

    Both doors out — leaving, and redeeming an invite into somewhere else — are
    closed to them until they hand the lead on (Q23). They are still here to be
    asked, so the household should not have a lead chosen for it; that automatic
    succession is only for a lead who deletes their account and is gone.
    """
    household = await db.get(Household, user.household_id)
    if household is None or household.lead_user_id != user.id:
        return False
    return await household_user_count(db, user.household_id) > 1


async def withdraw_invites(db: AsyncSession, household_id: uuid.UUID, issued_by: uuid.UUID) -> None:
    """Delete the invites somebody issued for a household that nobody has used.

    An invite speaks for the lead who issued it (Q23), so it stops speaking once
    they no longer lead: when they hand over, leave, are removed or delete their
    account. Otherwise a code still in their pocket would let them (or whoever
    they give it to) back in without the household's current lead having said
    yes. Redeemed invites stay, because they are the record of who let whom in.
    """
    await db.execute(
        delete(HouseholdInvite).where(
            HouseholdInvite.household_id == household_id,
            HouseholdInvite.created_by_user_id == issued_by,
            HouseholdInvite.accepted_at.is_(None),
        )
    )


async def came_back(db: AsyncSession, household_id: uuid.UUID) -> None:
    """Take back the warning that this household will be deleted for never
    having been used (`services/reaping.py`), because somebody is here.

    Staged in the caller's transaction by every way of signing in, and by
    `deps.get_current_user` for a token somebody already held. Recorded on the
    household rather than read from the tokens later, because signing out
    deletes the token, and the visit with it (#328).
    """
    cleared = await db.execute(
        update(Household)
        .where(Household.id == household_id, Household.reap_warned_at.is_not(None))
        .values(reap_warned_at=None)
        .execution_options(synchronize_session=False)
    )
    if cleared.rowcount:
        log_event("reaping.cancelled", household_id=household_id)


class MembershipChanged(Exception):
    """The person this request is about is not in the household it read them
    in: another request moved or deleted them before this one got its turn."""


async def lock_households(db: AsyncSession, *household_ids: uuid.UUID) -> dict[uuid.UUID, Household]:
    """Hold these households' guest lists still until the transaction ends, and
    return the ones that still exist, as they are now.

    Every path that adds or removes a member, or decides something from who is
    in a household, takes this first (#325). Without it, "is anybody left?" and
    the delete that follows are two statements, and somebody could join between
    them and be deleted with the household, or two people could each count the
    other and leave a household behind with nobody in it.

    Locked in id order, so two requests that both need the same two households
    queue instead of deadlocking. That only holds if nothing else is locked
    yet, so it comes before the first write.

    `FOR NO KEY UPDATE` is the lock on Postgres, where the UPDATE after it adds
    nothing. That strength, and not a plain FOR UPDATE, because it is enough
    for callers of this (and the billing webhook) to exclude each other, while
    a housemate adding a recipe, whose foreign key locks the row for sharing,
    is not held up by it or deadlocked with it. SQLite has no row locks and
    drops the clause, so there the UPDATE is the lock: it takes the one write
    lock, and whoever comes second waits at this line and then reads what the
    first committed.
    """
    ids = set(household_ids)
    await db.execute(
        select(Household.id).where(Household.id.in_(ids)).order_by(Household.id).with_for_update(key_share=True)
    )
    await db.execute(
        update(Household)
        .where(Household.id.in_(ids))
        .values(name=Household.name)
        .execution_options(synchronize_session=False)
    )
    result = await db.execute(select(Household).where(Household.id.in_(ids)).execution_options(populate_existing=True))
    return {household.id: household for household in result.scalars()}


async def lock_membership(db: AsyncSession, user: User, *other_ids: uuid.UUID) -> dict[uuid.UUID, Household]:
    """`lock_households` for the household `user` is in (and any others the
    caller is about to touch), then make sure they are still in it. The user is
    re-read, so everything decided after this is decided on what is true now.
    Raises `MembershipChanged` if they have been moved or deleted since."""
    household_id = user.household_id
    households = await lock_households(db, household_id, *other_ids)
    current = await db.get(User, user.id, populate_existing=True)
    if current is None or current.household_id != household_id or household_id not in households:
        raise MembershipChanged
    return households


class WouldEmptyHousehold(Exception):
    """The move would leave nobody behind, which collects the household, and
    the caller was not cleared to delete it. Only a race gets here: the caller
    counted other members, and they left before the move did."""


async def move_user_to_household(
    db: AsyncSession, user: User, target_household_id: uuid.UUID, *, may_collect: bool
) -> bool:
    """Move one person into another household. Returns True if the household
    they left was collected because they were the last one in it.

    Only the `household_id` moves. Recipes, meals, plans, lists and cooked
    history belong to the household rather than to the person (Q20), and their
    tokens hang off `user_id`, so nothing is revoked and nothing is copied — the
    next request they make simply resolves somewhere else (`deps.py`). The one
    thing withdrawn is any unused invite they issued for the household they
    left (`withdraw_invites`).

    `may_collect` is the caller saying that deleting the household is allowed,
    which only a redeem whose caller gave their password can say. It is checked
    here, where the decision takes effect, rather than trusted from the count
    the caller made first: everybody else can leave in between, and then this
    move is the one that empties the household. `WouldEmptyHousehold` if so.

    Callers check `leads_alongside_others` first and refuse with a 409 naming the
    way out; a lead reaching here with members behind them is a bug rather than
    a user error, so it raises instead of quietly picking their replacement.
    """
    origin_id = user.household_id
    if origin_id == target_household_id:
        raise ValueError("move_user_to_household called with the household the user is already in")
    if target_household_id not in await lock_membership(db, user, target_household_id):
        raise MembershipChanged

    successor = await next_lead(db, origin_id, excluding=user.id)
    if successor is None and not may_collect:
        raise WouldEmptyHousehold
    origin = await db.get(Household, origin_id)
    if successor is not None and origin is not None and origin.lead_user_id == user.id:
        raise ValueError("move_user_to_household called for a lead who has not handed over")

    user.household_id = target_household_id
    if origin is not None and origin.billing_user_id == user.id:
        # A payer who has gone cannot open the portal from outside, so the
        # household stops naming them; the lead gets the configured page. The
        # routers refuse this while it would still charge them.
        origin.billing_user_id = None
    await db.flush()

    if successor is None:
        # They were the last one out, so the library they leave behind is
        # unreachable forever — the same reasoning as deleting the last account.
        await delete_household_data(db, origin_id)
        return True
    await withdraw_invites(db, origin_id, user.id)
    return False


async def delete_household_data(db: AsyncSession, household_id: uuid.UUID) -> None:
    """Delete everything belonging to a household, then the household itself.

    The order is load-bearing and is *not* left to the database. Only some of
    these relationships carry an `ondelete` — the `household_id` columns
    deliberately carry none, so Postgres refuses a household delete while any of
    its rows survive — and SQLite historically didn't enforce them at all. Doing
    it explicitly, parent-last, behaves identically on both.

    Children with `ondelete="CASCADE"` (recipe_ingredients, meal_recipes,
    meal_ingredients, plan_meals, list_items, list_item_sources) go with their
    parents and aren't repeated here.

    Everybody in the household goes with it, so it takes the lock itself
    rather than trusting every caller to have: anyone still joining either is
    in before this and was counted, or finds the household gone.
    """
    await lock_households(db, household_id)
    # Cooked history first: its meal/recipe/plan_meal columns are SET NULL, so
    # leaving it until later would blank them out row by row for no reason.
    await db.execute(delete(CookedEvent).where(CookedEvent.household_id == household_id))
    # Same shape: its meal/recipe links are SET NULL, so it goes before them too.
    await db.execute(delete(FreezerItem).where(FreezerItem.household_id == household_id))
    # Lists before plans: list_item_sources point at plan_meals, SET NULL, so
    # the other way round would blank them one by one before deleting them.
    await db.execute(delete(ShoppingList).where(ShoppingList.household_id == household_id))
    await db.execute(delete(Plan).where(Plan.household_id == household_id))
    await db.execute(delete(Meal).where(Meal.household_id == household_id))
    # Photos before their recipes. The cascade would take them, but this
    # module says its order out loud rather than trusting two engines (Q20).
    await db.execute(delete(RecipePhoto).where(RecipePhoto.household_id == household_id))
    await db.execute(delete(Recipe).where(Recipe.household_id == household_id))
    # Ingredients last of the food: list items and meal/recipe lines reference
    # them without a cascade, so they must already be gone.
    await db.execute(delete(Ingredient).where(Ingredient.household_id == household_id))
    await db.execute(delete(Supermarket).where(Supermarket.household_id == household_id))
    await db.execute(delete(HouseholdInvite).where(HouseholdInvite.household_id == household_id))
    # The household points at its lead, and a household may point at one of
    # these users as its payer, so those references go before the users do.
    # `ondelete="SET NULL"` would also handle it, but this module makes its
    # order explicit rather than trusting two engines to agree (Q20).
    household = await db.get(Household, household_id)
    if household is not None:
        household.lead_user_id = None
        household.billing_user_id = None
        await db.flush()
    members = select(User.id).where(User.household_id == household_id)
    await db.execute(update(Household).where(Household.billing_user_id.in_(members)).values(billing_user_id=None))
    await db.execute(delete(AuthToken).where(AuthToken.user_id.in_(members)))
    await db.execute(delete(OAuthGrant).where(OAuthGrant.user_id.in_(members)))
    await db.execute(delete(UserIdentity).where(UserIdentity.user_id.in_(members)))
    await db.execute(delete(OidcFlow).where(or_(OidcFlow.user_id.in_(members), OidcFlow.result_user_id.in_(members))))
    await db.execute(delete(User).where(User.household_id == household_id))
    await db.execute(delete(Household).where(Household.id == household_id))


async def delete_user(db: AsyncSession, user: User) -> bool:
    """Delete one account. Returns True if the whole household went with it.

    Last one out takes the data: an unreachable household would sit in the
    database forever, which is precisely what a deletion request is asking us
    not to do.

    Otherwise only the person goes. What they contributed stays, because it
    belongs to the household rather than to them — `Recipe.created_by`,
    `CookedEvent.created_by` and `HouseholdInvite.accepted_by_user_id` are all
    SET NULL, so "cooked 12×" survives the cook leaving. Their tokens cascade.

    Counted under the household's lock, so nobody can join between the count
    and the delete. `MembershipChanged` if the account has already gone.
    """
    household_id = user.household_id
    await lock_membership(db, user)
    if await household_user_count(db, household_id) <= 1:
        await delete_household_data(db, household_id)
        return True

    # A lead who deletes their account still has to leave one behind (Q23), and
    # nobody is around to be asked which — the longest-standing member takes it.
    # A household with a subscription and no lead is a support ticket.
    household = await db.get(Household, household_id)
    if household is not None and household.lead_user_id == user.id:
        household.lead_user_id = await next_lead(db, household_id, excluding=user.id)
        await db.flush()

    # Before the row goes: `created_by_user_id` is SET NULL, which would keep
    # their unused codes redeemable while blanking out who issued them.
    await withdraw_invites(db, household_id, user.id)
    # Wherever they were the payer stops naming them: an account that is gone
    # cannot open a portal. `DELETE /auth/me` refuses while it would still
    # charge them, so what is left behind here has stopped renewing.
    await db.execute(update(Household).where(Household.billing_user_id == user.id).values(billing_user_id=None))
    # Session, API and OAuth tokens cascade from the user row, and OAuth
    # connections with them, but be explicit: this is the one part where
    # leaving a stale credential behind would matter.
    await db.execute(delete(AuthToken).where(AuthToken.user_id == user.id))
    await db.execute(delete(OAuthGrant).where(OAuthGrant.user_id == user.id))
    # And the ways in through the identity provider (Q33), with any trip
    # there still in flight for them.
    await db.execute(delete(UserIdentity).where(UserIdentity.user_id == user.id))
    await db.execute(delete(OidcFlow).where(or_(OidcFlow.user_id == user.id, OidcFlow.result_user_id == user.id)))
    await db.delete(user)
    return False
