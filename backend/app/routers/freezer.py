"""Freezer stock (decision Q24): a running tab of what is in the freezer, in
batches, each linked to the meal or recipe it came from when it came from the
app and free text when it didn't.

Nothing here touches the plan or the shopping list. Freezing a batch is a
statement about the freezer, not about the week, and eating from it is not a
cooking — the cooked record was written when the batch was made.
"""

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from app.deps import CurrentUser, DbSession
from app.models import FreezerItem
from app.routers.meals import get_meal
from app.routers.skill import base_url
from app.schemas.freezer import (
    MAX_PORTIONS,
    FreezerAddIn,
    FreezerItemOut,
    FreezerItemUpdate,
    FreezerLabelIn,
    FreezerLabelOut,
    FreezerMoreIn,
    FreezerOut,
    FreezerTakeIn,
)
from app.serializers import freezer_item_out
from app.services import labels
from app.services.catalog import get_recipe
from app.services.freezer import add_batch, add_portions, get_item, list_freezer, take_portions

router = APIRouter(prefix="/freezer", tags=["freezer"])

NOT_FOUND = "that batch is not in the freezer; list what is via GET /freezer"


@router.get("", response_model=FreezerOut)
async def get_freezer(user: CurrentUser, db: DbSession) -> FreezerOut:
    """What is in the freezer, oldest batch first — that is the one to eat
    next. Each batch says how many portions are left and, when it came from
    the app, which meal or recipe it was; `total_portions` is the whole
    freezer in one number."""
    items = await list_freezer(db, user.household_id)
    return FreezerOut(
        items=[freezer_item_out(item) for item in items],
        total_portions=sum(i.portions for i in items),
        can_print_labels=labels.can_print(user.household),
    )


@router.post("", response_model=FreezerItemOut, status_code=status.HTTP_201_CREATED)
async def add_to_freezer(payload: FreezerAddIn, user: CurrentUser, db: DbSession) -> FreezerItemOut:
    """Put a batch in the freezer. Name it one way: `meal_id` for a meal
    (the batch takes the meal's name), `recipe_id` for a recipe (the title),
    or `label` for anything that did not come through the app — "mum's
    lasagne", "chicken stock". `portions` is how many are going in
    (default 1); `frozen_on` defaults to today.

    Every call adds a new batch, even for a dish already in there: two
    batches frozen a month apart are two things to eat oldest-first, and
    GET /freezer totals them. To correct a count use PATCH /freezer/{item_id}."""
    if payload.meal_id is not None:
        meal = await get_meal(db, user.household_id, payload.meal_id)
        if meal is None:
            raise HTTPException(status_code=422, detail=f"meal {payload.meal_id} not found; list meals via GET /meals")
        label, meal_id, recipe_id = meal.name, meal.id, None
    elif payload.recipe_id is not None:
        recipe = await get_recipe(db, user.household_id, payload.recipe_id)
        if recipe is None:
            raise HTTPException(
                status_code=422, detail=f"recipe {payload.recipe_id} not found; browse the library via GET /recipes"
            )
        label, meal_id, recipe_id = recipe.title, None, recipe.id
    else:
        assert payload.label is not None  # the schema validator guarantees exactly one
        if not payload.label.strip():
            raise HTTPException(status_code=422, detail="label cannot be blank; say what the batch is")
        label, meal_id, recipe_id = payload.label, None, None
    item = await add_batch(
        db,
        user.household_id,
        label=label,
        portions=payload.portions,
        meal_id=meal_id,
        recipe_id=recipe_id,
        note=payload.note,
        frozen_on=payload.frozen_on,
        user_id=user.id,
    )
    await db.commit()
    return freezer_item_out(item)


@router.patch("/{item_id}", response_model=FreezerItemOut)
async def update_freezer_item(
    item_id: uuid.UUID, payload: FreezerItemUpdate, user: CurrentUser, db: DbSession
) -> FreezerItemOut:
    """Correct a batch: set `portions` outright (a recount), rename it, change
    the note or the date it went in. To eat from it use
    POST /freezer/{item_id}/take instead, which also clears an emptied batch,
    and to add to it POST /freezer/{item_id}/add."""
    item = await get_item(db, user.household_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if payload.label is not None:
        if not payload.label.strip():
            raise HTTPException(status_code=422, detail="label cannot be blank; say what the batch is")
        item.label = payload.label.strip()
    if payload.portions is not None:
        item.portions = payload.portions
    if "note" in payload.model_fields_set:
        item.note = (payload.note or "").strip() or None
    if payload.frozen_on is not None:
        item.frozen_on = payload.frozen_on
    await db.commit()
    return freezer_item_out(item)


@router.post("/{item_id}/take", response_model=FreezerItemOut)
async def take_from_freezer(
    item_id: uuid.UUID, payload: FreezerTakeIn, user: CurrentUser, db: DbSession
) -> FreezerItemOut:
    """Take portions out to eat (default 1). The reply is the batch with what
    is left; when that reaches 0 the batch is gone from the freezer and the
    reply is the last you will hear of it. Asking for more than is there
    takes what is there — it is how "we finished the chilli" is said."""
    item = await get_item(db, user.household_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    snapshot = freezer_item_out(item)  # taken before the row may be deleted
    remaining = await take_portions(db, item, payload.portions)
    if remaining is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    await db.commit()
    return snapshot.model_copy(update={"portions": remaining})


@router.post("/{item_id}/add", response_model=FreezerItemOut)
async def add_more_to_batch(
    item_id: uuid.UUID, payload: FreezerMoreIn, user: CurrentUser, db: DbSession
) -> FreezerItemOut:
    """Put more portions in a batch that is already in the freezer (default 1):
    one more tub of the same cooking, or a take that turned out not to be. It
    adds to whatever is there now, so it is safe beside somebody else's take,
    where a PATCH of `portions` would overwrite it. Food cooked another day is
    a batch of its own: POST /freezer."""
    item = await get_item(db, user.household_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if await add_portions(db, item, payload.portions) is None:
        still_there = await db.scalar(select(FreezerItem.id).where(FreezerItem.id == item_id))
        if still_there is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        raise HTTPException(
            status_code=409,
            detail=(
                f"a batch holds at most {MAX_PORTIONS} portions and '{item.label}' would pass that; "
                "put the rest in as a new batch via POST /freezer"
            ),
        )
    await db.commit()
    await db.refresh(item)
    return freezer_item_out(item)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_from_freezer(item_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    """Take a whole batch out, whatever is left of it — binned, given away, or
    never there. Nothing else is touched."""
    item = await get_item(db, user.household_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    await db.delete(item)
    await db.commit()


@router.post("/{item_id}/label", response_model=FreezerLabelOut)
async def print_freezer_label(
    item_id: uuid.UUID, request: Request, user: CurrentUser, db: DbSession, payload: FreezerLabelIn | None = None
) -> FreezerLabelOut:
    """Print a label for a batch on the household's label printer: the dish
    name (shortened to fit), the date it was frozen and, when the batch came
    from a meal or recipe, a QR code that opens it. `copies` is how many
    (default 1, one per tub). Only when GET /freezer says `can_print_labels`;
    otherwise a 409 says how to set one up. Nothing about the batch changes."""
    item = await get_item(db, user.household_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    household = user.household
    copies = payload.copies if payload else 1
    fields = labels.label_fields(item, base_url(request))
    # Nothing is written, so release the pooled connection before waiting on
    # a printer that may take a while to wake.
    await db.commit()
    try:
        await labels.print_freezer_label(household, item, copies=copies, public_base=base_url(request))
    except labels.LabelError as exc:
        headers = {"Retry-After": exc.retry_after} if exc.retry_after else None
        raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers) from exc
    return FreezerLabelOut(printed=copies, dish=fields["dish"], qr="qr" in fields)
