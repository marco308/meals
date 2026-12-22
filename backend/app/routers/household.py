"""The household's own data, on its way out.

`GET /household/export` is the whole of it: one request that returns everything
the calling household owns. It is deliberately **free in every tier, forever**
(planning/08-freemium.md §1) — "take your data and go self-host" being one
request is what makes hosting somebody's data defensible, and it is the same
answer whether or not anyone is paying. Nothing in `app/limits.py` touches it,
and nothing ever should.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect
from starlette.types import Message, Send

from app.deps import CurrentUser, DbSession
from app.observability import log_event
from app.services import export

router = APIRouter(prefix="/household", tags=["household"])


async def a_place_to_export(user: CurrentUser) -> AsyncIterator[None]:
    """Hold one of the export places until the response is over, however it
    ends. A dependency rather than something the stream does for itself, so it
    lasts as long as the database session it is there to ration."""
    household_id = user.household_id
    refusal = export.downloads.begin(household_id)
    if refusal is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=refusal, headers={"Retry-After": "60"}
        )
    try:
        yield
    finally:
        export.downloads.end(household_id)


class _Download(StreamingResponse):
    """A stream that gives up on a client which has stopped reading. Without
    this it would wait, holding its database connection, until they left."""

    async def stream_response(self, send: Send) -> None:
        async def send_or_give_up(message: Message) -> None:
            try:
                async with asyncio.timeout(export.STALLED_AFTER):
                    await send(message)
            except TimeoutError:
                log_event("household.export_stalled")
                # Raised rather than ended politely: a clean finish would tell
                # the client that half a file was the whole of it.
                raise ClientDisconnect from None

        await super().stream_response(send_or_give_up)


@router.get(
    "/export",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"application/json": {}},
            "description": "The household's entire contents as one JSON document.",
        },
        429: {"description": "Your household already has an export running, or the server is busy with others."},
    },
)
async def export_household(
    user: CurrentUser, db: DbSession, request: Request, _: Annotated[None, Depends(a_place_to_export)]
) -> StreamingResponse:
    """Everything your household owns, as one JSON document.

    Recipes with their lines, the ingredient library, meals, plans, the cooked
    history, saved supermarkets, and every shopping list including the archived
    ones. Ids are kept so the file can be re-imported in principle, and each
    reference carries the name beside the id so it can be read without joining
    anything.

    It is streamed, so a large household starts arriving immediately rather than
    being assembled in memory first. There is no pagination and no partial
    export: the point is that one request is the whole of it.

    Free on every tier and never rate-limited by any of the household limits —
    leaving is not something a server should be able to make difficult. Exports
    do run one at a time per household and a few at a time per server, because
    each holds a database connection while you download it: a 429 means wait a
    moment, never that you have had your share.

    What is deliberately **not** here: passwords, API tokens and invite codes
    (credentials, and useless anywhere else), and this server's own bookkeeping
    about the household — its tier, any price, the ingest counter — which is
    what this deployment records *about* you rather than anything you made.
    """
    household = user.household
    # One line, after the fact: an export is a rare and consequential thing to
    # have happened, and "who pulled the whole household out" is worth being
    # able to find. Ids only, as everywhere else.
    log_event("household.exported", household_id=household.id, user_id=user.id)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    return _Download(
        export.stream_household(db, household, api_version=request.app.version),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="meals-export-{stamp}.json"'},
    )
