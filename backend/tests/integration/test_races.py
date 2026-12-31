"""Requests that arrive together: single-use codes, and the food (#324).

Invite codes (Q19) and reset codes (Q20) are single-use, and a check followed
by a separate write is not single-use: every request that reads the code before
the first one commits sees it as unspent. What makes them single-use is a
write that only one request can win, and these tests are the proof of it.

The food's races are the same shape with less at stake: a count written from a
copy, or a check followed by an insert.

They need what the rest of the suite deliberately goes without: transactions
that are actually isolated from each other. The shared engine in conftest is
one in-memory connection behind a StaticPool, so every session on it is one
transaction and a race cannot even be expressed. This file gives each test a
SQLite database of its own on disk with an ordinary connection pool, which is
enough for writers to take turns the way Postgres makes them. A barrier holds
every request just after it has found the code valid, which is the worst
interleaving there is, so the outcome doesn't depend on scheduling luck.

RACES_DATABASE_URL runs the file against another server instead, which is how to
see Postgres settle these. Every table in it is dropped first, so give it a
throwaway database: postgresql+asyncpg://postgres:x@127.0.0.1:55432/postgres.
"""

import asyncio
import os
import uuid
from types import ModuleType

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import limits
from app.database import Base, enforce_sqlite_foreign_keys, get_db
from app.main import app
from app.models import AuthToken, CookedEvent, HouseholdInvite, Ingredient, ListItem, Recipe, ShoppingList, User
from app.routers import auth as auth_router
from app.routers import freezer as freezer_router
from app.routers import plans as plans_router
from tests.conftest import create_meal, create_plan, create_recipe, get_list, register

PASSWORD = "a-strong-password"
RACERS = 5


@pytest.fixture
async def racing_engine(tmp_path):
    elsewhere = os.environ.get("RACES_DATABASE_URL")
    engine = create_async_engine(elsewhere or f"sqlite+aiosqlite:///{tmp_path / 'races.db'}")
    if not elsewhere:
        enforce_sqlite_foreign_keys(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def client(racing_engine):
    """Shadows conftest's `client` for this module, so the shared builders run
    against the racing engine."""
    maker = async_sessionmaker(racing_engine, expire_on_commit=False)

    async def override_get_db():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


@pytest.fixture
def sessions(racing_engine):
    return async_sessionmaker(racing_engine, expire_on_commit=False)


def all_at_once(
    monkeypatch, name: str, parties: int, *, on: ModuleType | type = auth_router, sql: str | None = None
) -> None:
    """Hold the first `parties` calls to `on.<name>` until all of them have
    been made, then release them together. With `sql`, only calls whose
    statement contains that text count."""
    barrier = asyncio.Barrier(parties)
    real = getattr(on, name)
    arrived = 0

    async def held(*args, **kwargs):
        nonlocal arrived
        result = await real(*args, **kwargs)
        if sql is None or any(sql in str(arg) for arg in args):
            arrived += 1
            if arrived <= parties:
                async with asyncio.timeout(10):  # a request that never arrives must fail the test, not hang it
                    await barrier.wait()
        return result

    monkeypatch.setattr(on, name, held)


def headers(auth: dict) -> dict:
    return {"Authorization": f"Bearer {auth['token']}"}


async def an_invite(client, lead: dict) -> str:
    response = await client.post("/auth/invites", json={}, headers=headers(lead))
    assert response.status_code == 201, response.text
    return response.json()["code"]


class TestOneInviteAdmitsOnePerson:
    async def test_registrations_racing_for_one_code(self, client, sessions, monkeypatch):
        lead = await register(client, email="lead@example.com", name="Lead")
        code = await an_invite(client, lead)
        all_at_once(monkeypatch, "_find_invite", RACERS)

        responses = await asyncio.gather(
            *(
                client.post(
                    "/auth/register",
                    json={
                        "email": f"racer{i}@example.com",
                        "password": PASSWORD,
                        "display_name": f"Racer {i}",
                        "invite_code": code,
                    },
                )
                for i in range(RACERS)
            )
        )

        assert sorted(r.status_code for r in responses) == [201] + [400] * (RACERS - 1)
        winner = next(r.json() for r in responses if r.status_code == 201)
        for loser in (r for r in responses if r.status_code == 400):
            assert loser.json()["detail"] == auth_router.INVITE_INVALID

        async with sessions() as db:
            members = (
                (await db.execute(select(User).where(User.household_id == uuid.UUID(lead["user"]["household_id"]))))
                .scalars()
                .all()
            )
            assert sorted(m.email for m in members) == ["lead@example.com", winner["user"]["email"]]
            # The losers' accounts went with their rollback rather than landing
            # somewhere else, so every one of them can still register.
            assert len((await db.execute(select(User))).scalars().all()) == 2
            invite = (await db.execute(select(HouseholdInvite))).scalar_one()
            assert invite.accepted_by_user_id == uuid.UUID(winner["user"]["id"])

    async def test_signed_in_redeems_racing_for_one_code(self, client, sessions, monkeypatch):
        """Each racer is alone in a household with a recipe in it and says
        `force`, so the loser's household is exactly what a race lost the wrong
        way would delete."""
        host = await register(client, email="host@example.com", name="Host")
        code = await an_invite(client, host)
        racers = []
        for i in range(RACERS):
            auth = await register(client, email=f"racer{i}@example.com", name=f"Racer {i}")
            client.headers["Authorization"] = f"Bearer {auth['token']}"
            await create_recipe(client, title=f"Racer {i}'s chilli")
            del client.headers["Authorization"]
            racers.append(auth)
        all_at_once(monkeypatch, "_find_invite", RACERS)

        responses = await asyncio.gather(
            *(
                client.post(
                    "/auth/invites/redeem",
                    json={"code": code, "force": True, "password": PASSWORD},
                    headers=headers(racer),
                )
                for racer in racers
            )
        )

        assert sorted(r.status_code for r in responses) == [200] + [400] * (RACERS - 1)
        async with sessions() as db:
            in_host = (
                (await db.execute(select(User).where(User.household_id == uuid.UUID(host["user"]["household_id"]))))
                .scalars()
                .all()
            )
            assert len(in_host) == 2
            # One chilli went with the winner's household; every loser still
            # has theirs, in the household they never left.
            recipes = (await db.execute(select(Recipe))).scalars().all()
            assert len(recipes) == RACERS - 1
        for racer, response in zip(racers, responses, strict=True):
            if response.status_code == 400:
                me = await client.get("/auth/me", headers=headers(racer))
                assert me.json()["household_id"] == racer["user"]["household_id"]


class TestOneResetCodeSetsOnePassword:
    async def test_confirmations_racing_for_one_code(self, client, sessions, monkeypatch, settings_override):
        settings_override(SMTP_HOST="smtp.example.com", SMTP_FROM="meals@example.com")
        sent: list[str] = []

        async def fake_send(to: str, subject: str, body: str, *, purpose: str, **_ids) -> None:
            if purpose == "password_reset":  # registering sends a verification code too
                sent.append(next(line.strip() for line in body.splitlines() if line.strip().count("-") == 2))

        monkeypatch.setattr(auth_router, "send_email", fake_send)
        auth = await register(client)
        assert (await client.post("/auth/password-reset", json={"email": "marcus@example.com"})).status_code == 202
        (code,) = sent
        # Held after the code is checked and before it is spent.
        all_at_once(monkeypatch, "hash_password", 2)

        responses = await asyncio.gather(
            *(
                client.post("/auth/password/reset-confirm", json={"code": code, "new_password": f"new-password-{i}"})
                for i in range(2)
            )
        )

        assert sorted(r.status_code for r in responses) == [200, 400]
        async with sessions() as db:
            sessions_left = (
                await db.execute(
                    select(AuthToken).where(
                        AuthToken.user_id == uuid.UUID(auth["user"]["id"]), AuthToken.kind == "session"
                    )
                )
            ).scalars()
            # One code, one new session: the one the winner was handed.
            assert len(sessions_left.all()) == 1


@pytest.fixture
async def cook(client):
    """`client`, signed in."""
    client.headers["Authorization"] = f"Bearer {(await register(client))['token']}"
    return client


async def together(*requests) -> list:
    return await asyncio.gather(*requests)


class TestTheFreezerCountsEveryPortion:
    async def batch(self, client, portions: int) -> str:
        response = await client.post("/freezer", json={"label": "chilli", "portions": portions})
        return f"/freezer/{response.json()['id']}"

    async def test_everybody_who_takes_one_takes_one(self, cook, monkeypatch):
        batch = await self.batch(cook, 5)
        all_at_once(monkeypatch, "get_item", 3, on=freezer_router)
        taken = await together(*(cook.post(f"{batch}/take", json={"portions": 1}) for _ in range(3)))
        assert sorted(r.json()["portions"] for r in taken) == [2, 3, 4]
        assert (await cook.get("/freezer")).json()["total_portions"] == 2

    async def test_the_last_portion_goes_to_one_of_them(self, cook, monkeypatch):
        batch = await self.batch(cook, 1)
        all_at_once(monkeypatch, "get_item", 2, on=freezer_router)
        taken = await together(*(cook.post(f"{batch}/take", json={"portions": 1}) for _ in range(2)))
        assert sorted(r.status_code for r in taken) == [200, 404]
        assert (await cook.get("/freezer")).json()["items"] == []

    async def test_adding_and_taking_both_count(self, cook, monkeypatch):
        batch = await self.batch(cook, 4)
        all_at_once(monkeypatch, "get_item", 3, on=freezer_router)
        done = await together(
            cook.post(f"{batch}/add", json={}),
            cook.post(f"{batch}/add", json={"portions": 2}),
            cook.post(f"{batch}/take", json={"portions": 1}),
        )
        assert [r.status_code for r in done] == [200, 200, 200]
        assert (await cook.get("/freezer")).json()["total_portions"] == 6


class TestOnePressIsOneCooking:
    async def planned(self, client) -> str:
        recipe = await create_recipe(client)
        meal = await create_meal(client, recipe_ids=[recipe["id"]])
        plan = await create_plan(client)
        added = await client.post(f"/plans/{plan['id']}/meals", json={"meal_id": meal["id"]})
        return f"/plans/{plan['id']}/meals/{added.json()['meals'][0]['id']}/cooked"

    async def test_two_devices_marking_it_cooked(self, cook, sessions, monkeypatch):
        cooked = await self.planned(cook)
        all_at_once(monkeypatch, "get_plan", 2, on=plans_router)
        marked = await together(cook.post(cooked), cook.post(cooked))
        assert [r.status_code for r in marked] == [200, 200]
        async with sessions() as db:
            events = (await db.execute(select(CookedEvent.subject))).scalars().all()
        assert sorted(events) == ["meal", "recipe"]
        assert (await cook.get("/recipes")).json()[0]["times_cooked"] == 1

    async def test_two_devices_taking_it_back(self, cook, monkeypatch):
        cooked = await self.planned(cook)
        await cook.post(cooked)
        all_at_once(monkeypatch, "get_plan", 2, on=plans_router)
        undone = await together(cook.delete(cooked), cook.delete(cooked))
        assert [r.status_code for r in undone] == [200, 200]
        assert (await cook.get("/recipes")).json()[0]["times_cooked"] == 0


class TestCheckedThenInserted:
    """Whoever is second gets what they would have got a moment later."""

    async def test_one_food_added_twice_is_one_ingredient(self, cook, sessions, monkeypatch):
        all_at_once(monkeypatch, "enforce", RACERS, on=limits)
        added = await together(*(cook.post("/ingredients", json={"name": "saffron"}) for _ in range(RACERS)))
        assert [r.status_code for r in added] == [201] * RACERS
        async with sessions() as db:
            (saffron,) = (await db.execute(select(Ingredient.id))).scalars().all()
        assert {r.json()["id"] for r in added} == {str(saffron)}

    async def test_losing_that_race_costs_the_rest_of_the_request_nothing(self, cook, monkeypatch):
        """The recipe is already staged when its ingredient turns out to be
        somebody else's: it has to survive that."""
        lines = [{"name": "saffron", "quantity": 1, "unit": "g"}]
        # Held at the ingredient on Postgres. SQLite has one writer, so there the
        # second recipe can't be staged beside the first; hold them before it.
        held_at = "ingredients" if os.environ.get("RACES_DATABASE_URL") else "recipes"
        all_at_once(monkeypatch, "enforce", 2, on=limits, sql=held_at)
        first, second = await together(
            *(cook.post("/recipes", json={"title": title, "ingredients": lines}) for title in ("Paella", "Risotto"))
        )
        assert (first.status_code, second.status_code) == (201, 201)
        assert first.json()["ingredients"][0]["ingredient_id"] == second.json()["ingredients"][0]["ingredient_id"]
        assert [r["title"] for r in (await cook.get("/recipes")).json()] == ["Paella", "Risotto"]

    async def test_one_meal_planned_twice(self, cook, monkeypatch):
        meal = await create_meal(cook, loose_ingredients=[{"name": "peas", "quantity": 200, "unit": "g"}])
        plan = await create_plan(cook)
        await get_list(cook)
        all_at_once(monkeypatch, "enforce", 2, on=limits)
        path = f"/plans/{plan['id']}/meals"
        added = await together(*(cook.post(path, json={"meal_id": meal["id"]}) for _ in range(2)))
        assert sorted(r.status_code for r in added) == [201, 409]
        assert "already in plan" in next(r.json()["detail"] for r in added if r.status_code == 409)
        (peas,) = (await get_list(cook))["items"]
        assert peas["quantity"] == 200


class TestOneLiveList:
    READS_THE_LIST = "FROM shopping_lists"

    async def lists(self, sessions) -> list[str]:
        async with sessions() as db:
            return sorted((await db.execute(select(ShoppingList.status))).scalars().all())

    async def test_first_looks_at_once_make_one_list(self, cook, sessions, monkeypatch):
        all_at_once(monkeypatch, "execute", RACERS, on=AsyncSession, sql=self.READS_THE_LIST)
        looks = await together(*(cook.get("/shopping-list") for _ in range(RACERS)))
        assert [r.status_code for r in looks] == [200] * RACERS
        assert len({r.json()["id"] for r in looks}) == 1
        assert await self.lists(sessions) == ["active"]

    @pytest.mark.parametrize(("finish", "kept"), [("archive", 0), ("clear-basket", 1)])
    async def test_two_phones_finishing_one_shop(self, cook, sessions, monkeypatch, finish, kept):
        for name in ("milk", "bread"):
            await cook.post("/shopping-list/items", json={"name": name})
        bread = next(i for i in (await get_list(cook))["items"] if i["name"] == "bread")
        await cook.patch(f"/shopping-list/items/{bread['id']}", json={"checked": True})

        all_at_once(monkeypatch, "execute", 2, on=AsyncSession, sql=self.READS_THE_LIST)
        first, second = await together(*(cook.post(f"/shopping-list/{finish}") for _ in range(2)))
        assert (first.status_code, second.status_code) == (200, 200)
        assert first.json() == second.json()
        assert first.json()["kept_items"] == kept
        assert await self.lists(sessions) == ["active", "archived"]
        assert len((await get_list(cook))["items"]) == kept

    @pytest.mark.parametrize("already_listed", [False, True])
    async def test_one_add_sent_twice_is_one_add(self, cook, sessions, monkeypatch, already_listed):
        """A phone that gave up waiting and sent it again while the first copy
        was still being answered."""
        await cook.post("/ingredients", json={"name": "milk"})
        await get_list(cook)
        if already_listed:
            await cook.post("/shopping-list/items", json={"name": "milk", "quantity": 1, "unit": "l"})
        add = {"id": str(uuid.uuid4()), "name": "milk", "quantity": 1, "unit": "l"}
        all_at_once(monkeypatch, "execute", 2, on=AsyncSession, sql="client_key = ")
        sent = await together(*(cook.post("/shopping-list/items", json=add) for _ in range(2)))
        assert sorted(r.status_code for r in sent) == [200, 201]
        assert sent[0].json()["id"] == sent[1].json()["id"]
        async with sessions() as db:
            (line,) = (await db.execute(select(ListItem))).scalars().all()
            assert line.quantity == (2000 if already_listed else 1000)
