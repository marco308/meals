import json
import threading
import uuid

import pytest

from app.database import get_db
from app.main import app
from app.routers import recipes as recipes_router
from app.schemas.catalog import MAX_RECIPE_MINUTES, MAX_TAG_LENGTH
from app.services import recipe_parser
from tests.conftest import create_meal, create_plan, create_recipe, fixture_html, get_list, item_by_name


@pytest.fixture
def request_sessions(client, monkeypatch) -> list:
    """The database session each request is handed, in order, so a test can
    look at what a request holds while it is waiting on something else."""
    sessions: list = []
    serve = app.dependency_overrides[get_db]  # the client fixture's test database

    async def recording():
        async for session in serve():
            sessions.append(session)
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, recording)
    return sessions


class TestCreateRecipe:
    async def test_manual_recipe_with_lines(self, auth_client):
        recipe = await create_recipe(auth_client)
        assert recipe["parse_source"] == "manual"
        assert recipe["edited"] is False
        lines = {line["name"]: line for line in recipe["ingredients"]}
        assert lines["minced beef"]["quantity"] == 500
        assert lines["minced beef"]["display"] == "500 g"
        assert lines["chopped tomatoes"]["unit"] == "tin"
        assert lines["chopped tomatoes"]["display"] == "2 tins"
        assert lines["minced beef"]["aisle"] == "🥩"

    async def test_kg_normalised_and_displayed_upgraded(self, auth_client):
        recipe = await create_recipe(
            auth_client,
            title="Mash",
            ingredients=[{"name": "potato", "quantity": 1.5, "unit": "kg"}],
        )
        line = recipe["ingredients"][0]
        assert (line["quantity"], line["unit"]) == (1500, "g")
        assert line["display"] == "1.5 kg"

    async def test_banned_unit_422_with_conversion_hint(self, auth_client):
        response = await auth_client.post(
            "/recipes",
            json={"title": "Bad units", "ingredients": [{"name": "flour", "quantity": 2, "unit": "cups"}]},
        )
        assert response.status_code == 422
        assert "240 ml" in response.text

    async def test_quantity_without_unit_422(self, auth_client):
        response = await auth_client.post(
            "/recipes", json={"title": "No unit", "ingredients": [{"name": "onion", "quantity": 2}]}
        )
        assert response.status_code == 422
        assert "unit is required" in response.text

    async def test_non_finite_quantity_422_and_nothing_saved(self, auth_client):
        """`1e400` is standard JSON and parses to infinity; stored on a line,
        it made the recipe unreadable."""
        response = await auth_client.post(
            "/recipes",
            content='{"title": "Rice", "ingredients": [{"name": "rice", "quantity": 1e400, "unit": "g"}]}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422
        assert "ingredient 'rice': quantity must be a finite number" in response.text
        assert (await auth_client.get("/recipes")).json() == []

    async def test_shared_ingredients_are_canonical(self, auth_client):
        first = await create_recipe(auth_client)
        second = await create_recipe(
            auth_client,
            title="Cottage Pie",
            ingredients=[{"name": "Minced Beef", "quantity": 500, "unit": "g"}],
        )
        beef_first = next(line for line in first["ingredients"] if line["name"] == "minced beef")
        beef_second = second["ingredients"][0]
        assert beef_first["ingredient_id"] == beef_second["ingredient_id"]

    async def test_same_url_returns_existing_recipe_unchanged(self, auth_client):
        url = "https://example.com/spag-bol"
        first = await create_recipe(auth_client, source_url=url)
        response = await auth_client.post(
            "/recipes", json={"title": "A different title", "source_url": url, "parse_source": "ai"}
        )
        assert response.status_code == 200  # not 201 — cached, never duplicated or clobbered
        assert response.json()["id"] == first["id"]
        assert response.json()["title"] == "Spaghetti Bolognese"

    async def test_a_url_stored_while_this_request_was_working_is_returned(self, auth_client, monkeypatch):
        """Two requests for one URL both see it missing, and the unique
        constraint refuses the second insert. That was a 500; it is the same
        cache hit as above, found a moment later."""
        url = "https://example.com/spag-bol"
        first = await create_recipe(auth_client, source_url=url)
        find = recipes_router._find_by_url
        lookups: list[str] = []

        async def looked_before_the_other_request_committed(db, household_id, source_url):
            lookups.append(source_url)
            return None if len(lookups) == 1 else await find(db, household_id, source_url)

        monkeypatch.setattr(recipes_router, "_find_by_url", looked_before_the_other_request_committed)
        response = await auth_client.post(
            "/recipes", json={"title": "A retry", "source_url": url, "parse_source": "ai"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["id"] == first["id"]

    async def test_a_source_url_that_does_not_parse_is_still_stored(self, auth_client):
        """The ingest event logs the URL's host, and urlparse raises on an
        unclosed IPv6 bracket: that was a 500 after the recipe was committed."""
        response = await auth_client.post(
            "/recipes", json={"title": "Mystery", "source_url": "http://[::1/x", "parse_source": "ai"}
        )
        assert response.status_code == 201, response.text

    @pytest.mark.parametrize("field", ["prep_minutes", "cook_minutes"])
    async def test_times_past_a_year_are_refused(self, auth_client, field):
        """Both columns are int4 on Postgres, so with no ceiling a big enough
        number was accepted here and failed the insert as a 500."""
        response = await auth_client.post("/recipes", json={"title": "Forever stew", field: 99_999_999_999})
        assert response.status_code == 422
        recipe = await create_recipe(auth_client, **{field: MAX_RECIPE_MINUTES})  # a year still goes in
        patched = await auth_client.patch(f"/recipes/{recipe['id']}", json={field: MAX_RECIPE_MINUTES + 1})
        assert patched.status_code == 422

    async def test_an_empty_source_url_is_no_source_url(self, auth_client):
        """`source_url` is the parse-once cache key (Q3), and models often send
        "" through submit_recipe. Used as a key, "" made every hand-typed recipe
        the same page: the second came back as the first, with a 200, and was
        thrown away."""
        lasagne = await create_recipe(auth_client, title="Lasagne", source_url="")
        pancakes = await create_recipe(auth_client, title="Pancakes", source_url="")
        crumble = await create_recipe(auth_client, title="Crumble", source_url="   ")
        assert len({lasagne["id"], pancakes["id"], crumble["id"]}) == 3
        assert {recipe["source_url"] for recipe in (lasagne, pancakes, crumble)} == {None}
        library = await auth_client.get("/recipes")
        assert [recipe["title"] for recipe in library.json()] == ["Crumble", "Lasagne", "Pancakes"]

    async def test_a_padded_source_url_is_the_same_cache_key(self, auth_client):
        """Stripped on POST /recipes as on /recipes/ingest, so the two routes
        into the library agree on what a URL is."""
        first = await create_recipe(auth_client, source_url="  https://example.com/spag-bol\n")
        assert first["source_url"] == "https://example.com/spag-bol"
        again = await auth_client.post(
            "/recipes", json={"title": "Spag bol again", "source_url": "https://example.com/spag-bol"}
        )
        assert again.status_code == 200
        assert again.json()["id"] == first["id"]


class TestIngest:
    @pytest.fixture
    def fetch_stub(self, monkeypatch):
        calls: list[str] = []

        def install(html: str):
            async def fake_fetch(url: str) -> str:
                calls.append(url)
                return html

            monkeypatch.setattr(recipe_parser, "fetch_page", fake_fetch)
            return calls

        return install

    async def test_ingest_parses_jsonld(self, auth_client, fetch_stub):
        fetch_stub(fixture_html("jsonld_simple.html"))
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/chilli"})
        assert response.status_code == 200
        body = response.json()
        assert body["cached"] is False
        assert body["recipe"]["title"] == "Best Ever Chilli Con Carne"
        assert body["recipe"]["parse_source"] == "jsonld"
        assert body["recipe"]["servings"] == 4
        beef = next(line for line in body["recipe"]["ingredients"] if line["name"] == "minced beef")
        assert (beef["quantity"], beef["unit"]) == (500, "g")

    async def test_ingest_stores_amounts_after_italian_ingredient_names(self, auth_client, fetch_stub):
        # These lines are from the Recipe JSON-LD for GialloZafferano's Patate al forno.
        ingredients = ["Patate (a pasta gialla) 1 kg", "Aglio 2 spicchi", "Sale fino q.b."]
        node = {"@type": "Recipe", "name": "Patate al forno", "recipeIngredient": ingredients}
        fetch_stub(f'<html lang="it"><script type="application/ld+json">{json.dumps(node)}</script></html>')

        url = "https://ricette.giallozafferano.it/Patate-al-forno.html"
        response = await auth_client.post("/recipes/ingest", json={"url": url})

        assert response.status_code == 200
        lines = response.json()["recipe"]["ingredients"]
        assert [(line["name"], line["quantity"], line["unit"], line["raw"]) for line in lines] == [
            ("patate", 1000, "g", ingredients[0]),
            ("aglio", 2, "clove", ingredients[1]),
            ("sale fino", None, None, ingredients[2]),
        ]

    async def test_reingesting_returns_cache_without_fetching(self, auth_client, fetch_stub):
        calls = fetch_stub(fixture_html("jsonld_simple.html"))
        first = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/chilli"})
        second = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/chilli"})
        assert second.json()["cached"] is True
        assert second.json()["recipe"]["id"] == first.json()["recipe"]["id"]
        assert len(calls) == 1  # parse once, reuse forever

    async def test_page_without_jsonld_422_tells_ai_what_to_do(self, auth_client, fetch_stub):
        fetch_stub(fixture_html("no_jsonld.html"))
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/stew"})
        assert response.status_code == 422
        assert "POST /recipes" in response.json()["detail"]

    async def test_fetch_failure_422_keeps_the_hint(self, auth_client, monkeypatch):
        """A 4xx, never a 5xx: proxies (Cloudflare) replace origin 5xx bodies
        with their own page, so a 502's read-it-yourself hint never arrives."""

        async def failing_fetch(url: str) -> str:
            raise recipe_parser.RecipeFetchError(
                f"fetching {url} failed with HTTP 403; if you can read the page yourself, "
                "submit the structured recipe via POST /recipes"
            )

        monkeypatch.setattr(recipe_parser, "fetch_page", failing_fetch)
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/blocked"})
        assert response.status_code == 422
        assert "POST /recipes" in response.json()["detail"]

    async def test_non_http_url_rejected(self, auth_client):
        response = await auth_client.post("/recipes/ingest", json={"url": "ftp://example.com/x"})
        assert response.status_code == 422

    async def test_a_url_that_does_not_parse_is_a_422_with_the_hint(self, auth_client):
        """urlparse raises ValueError on an unclosed IPv6 bracket; that was a 500."""
        response = await auth_client.post("/recipes/ingest", json={"url": "http://[::1/x"})
        assert response.status_code == 422
        assert "POST /recipes" in response.json()["detail"]

    async def test_a_page_that_says_more_than_a_recipe_holds_is_trimmed_to_fit(self, auth_client, fetch_stub):
        """A yield of "500 ml" and 150 lines each failed validation after the
        ingest had been charged, as a 500."""
        node = {
            "@type": "Recipe",
            "name": "Stock",
            "recipeYield": "Makes 500 ml",
            "recipeIngredient": [f"{n} g bones" for n in range(1, 151)],
        }
        fetch_stub(f'<script type="application/ld+json">{json.dumps(node)}</script>')
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/stock"})
        assert response.status_code == 200, response.text
        recipe = response.json()["recipe"]
        assert recipe["servings"] is None
        assert len(recipe["ingredients"]) == 100

    async def test_json_ld_too_deep_to_read_is_a_422_with_the_hint(self, auth_client, fetch_stub):
        nested = "[" * 5_000 + '"Soup"' + "]" * 5_000
        fetch_stub(f'<script type="application/ld+json">{{"@type": "Recipe", "name": {nested}}}</script>')
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/deep"})
        assert response.status_code == 422
        assert "POST /recipes" in response.json()["detail"]

    async def test_the_page_is_parsed_off_the_event_loop(self, auth_client, fetch_stub, monkeypatch):
        """Parsing is CPU work on markup somebody else chose, and this process
        has one event loop for every household."""
        fetch_stub(fixture_html("jsonld_simple.html"))
        parse = recipe_parser.extract_recipe
        threads: list[threading.Thread] = []

        def spy(html: str, url: str | None = None):
            threads.append(threading.current_thread())
            return parse(html, url)

        monkeypatch.setattr(recipe_parser, "extract_recipe", spy)
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/chilli"})
        assert response.status_code == 200
        assert threads and threads[0] is not threading.main_thread()

    async def test_no_database_transaction_is_held_across_the_fetch(self, auth_client, request_sessions, monkeypatch):
        """A page may take the whole fetch timeout, and a request holding a
        pooled connection all the while let a handful of slow ingests starve
        every other request of one."""
        held: list[bool] = []

        async def fetch(url: str) -> str:
            held.append(request_sessions[-1].in_transaction())
            return fixture_html("jsonld_simple.html")

        monkeypatch.setattr(recipe_parser, "fetch_page", fetch)
        response = await auth_client.post("/recipes/ingest", json={"url": "https://example.com/chilli"})
        assert response.status_code == 200
        assert held == [False]

    async def test_two_ingests_of_one_url_at_once_share_one_recipe(self, auth_client, monkeypatch):
        """Both see the URL missing and both fetch it; the unique constraint
        refuses the second insert. That was a 500; it is parse-once working
        (Q3), so the second caller gets the first one's recipe."""
        url = "https://example.com/chilli"

        async def fetch_while_another_request_stores_it(fetched: str) -> str:
            other = await auth_client.post(
                "/recipes", json={"title": "Chilli (theirs)", "source_url": url, "parse_source": "ai"}
            )
            assert other.status_code == 201
            return fixture_html("jsonld_simple.html")

        monkeypatch.setattr(recipe_parser, "fetch_page", fetch_while_another_request_stores_it)
        response = await auth_client.post("/recipes/ingest", json={"url": url})
        assert response.status_code == 200, response.text
        assert response.json()["cached"] is True
        assert response.json()["recipe"]["title"] == "Chilli (theirs)"
        library = await auth_client.get("/recipes")
        assert [recipe["source_url"] for recipe in library.json()] == [url]


class TestBrowseAndEdit:
    async def test_a_wildcard_in_a_search_is_just_a_character(self, auth_client):
        for title in ("2% milk pudding", "Rice pudding", "snake_case cake"):
            await create_recipe(auth_client, title=title)

        async def found(search: str) -> list[str]:
            return [r["title"] for r in (await auth_client.get("/recipes", params={"search": search})).json()]

        assert await found("%") == ["2% milk pudding"]
        assert await found("2% MILK") == ["2% milk pudding"]
        assert await found("_") == ["snake_case cake"]
        assert await found("/") == []  # what escapes the others is searched for too

    async def test_the_time_filter_leaves_out_recipes_with_no_times(self, auth_client):
        await create_recipe(auth_client, title="No idea")
        await create_recipe(auth_client, title="Quick", cook_minutes=5)
        await create_recipe(auth_client, title="No cooking at all", prep_minutes=0, cook_minutes=0)
        quick = await auth_client.get("/recipes", params={"max_total_minutes": 5})
        assert [r["title"] for r in quick.json()] == ["No cooking at all", "Quick"]

    async def test_search_and_filters(self, auth_client):
        await create_recipe(auth_client, title="Spaghetti Bolognese", tags=["italian"], cook_minutes=45)
        await create_recipe(auth_client, title="Quick Stir-fry", tags=["asian"], cook_minutes=15, prep_minutes=10)

        by_search = await auth_client.get("/recipes", params={"search": "spag"})
        assert [r["title"] for r in by_search.json()] == ["Spaghetti Bolognese"]

        by_tag = await auth_client.get("/recipes", params={"tag": "Asian"})
        assert [r["title"] for r in by_tag.json()] == ["Quick Stir-fry"]

        quick = await auth_client.get("/recipes", params={"max_total_minutes": 30})
        assert [r["title"] for r in quick.json()] == ["Quick Stir-fry"]

    async def test_listing_carries_the_photo(self, auth_client):
        """The library listing shows thumbnails, so image_url rides along on
        the summary — otherwise every row would need its own detail fetch."""
        await create_recipe(auth_client, image_url="https://example.com/ragu.jpg")
        listing = await auth_client.get("/recipes")
        assert listing.json()[0]["image_url"] == "https://example.com/ragu.jpg"

    async def test_edit_replaces_and_clears_the_photo(self, auth_client):
        recipe = await create_recipe(auth_client, image_url="https://example.com/old.jpg")
        swapped = await auth_client.patch(f"/recipes/{recipe['id']}", json={"image_url": "https://example.com/new.jpg"})
        assert swapped.json()["image_url"] == "https://example.com/new.jpg"

        # An untouched photo stays put: PATCH only writes what was sent.
        kept = await auth_client.patch(f"/recipes/{recipe['id']}", json={"title": "Ragù"})
        assert kept.json()["image_url"] == "https://example.com/new.jpg"

        cleared = await auth_client.patch(f"/recipes/{recipe['id']}", json={"image_url": None})
        assert cleared.json()["image_url"] is None

    async def test_an_explicit_null_leaves_a_required_field_alone(self, auth_client):
        """`{"title": null}` used to write None into a NOT NULL column and 500.
        A null clears what may be empty (the photo, above); for the title and
        the tags it means "leave it", as it does on every other PATCH."""
        recipe = await create_recipe(auth_client, tags=["pasta"])
        response = await auth_client.patch(
            f"/recipes/{recipe['id']}", json={"title": None, "tags": None, "servings": 6}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["title"], body["tags"], body["servings"]) == ("Spaghetti Bolognese", ["pasta"], 6)

    async def test_get_unknown_recipe_404(self, auth_client):
        response = await auth_client.get("/recipes/00000000-0000-0000-0000-000000000000")
        assert response.status_code == 404
        assert "GET /recipes" in response.json()["detail"]

    async def test_edit_marks_edited_and_replaces_lines(self, auth_client):
        recipe = await create_recipe(auth_client)
        response = await auth_client.patch(
            f"/recipes/{recipe['id']}",
            json={"title": "Nonna's Ragù", "ingredients": [{"name": "minced pork", "quantity": 400, "unit": "g"}]},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["title"] == "Nonna's Ragù"
        assert body["edited"] is True
        assert [line["name"] for line in body["ingredients"]] == ["minced pork"]

    async def test_delete_unused_recipe(self, auth_client):
        recipe = await create_recipe(auth_client)
        response = await auth_client.delete(f"/recipes/{recipe['id']}")
        assert response.status_code == 204
        assert (await auth_client.get(f"/recipes/{recipe['id']}")).status_code == 404

    async def test_delete_recipe_in_meal_409(self, auth_client):
        recipe = await create_recipe(auth_client)
        meal = await auth_client.post("/meals", json={"name": "Spag bol", "recipe_ids": [recipe["id"]]})
        assert meal.status_code == 201
        response = await auth_client.delete(f"/recipes/{recipe['id']}")
        assert response.status_code == 409
        assert "meals" in response.json()["detail"]


class TestReparse:
    """On-demand refresh from the source page (issue #54). Parse once, reuse
    forever (Q3) is still the default — this is the deliberate exception, and
    it must never quietly discard the household's own corrections."""

    @pytest.fixture
    def fetch_stub(self, monkeypatch):
        """Swappable page content, so a test can 'correct' the source between
        the first ingest and the re-parse."""
        state = {"html": "", "calls": []}

        async def fake_fetch(url: str) -> str:
            state["calls"].append(url)
            return state["html"]

        monkeypatch.setattr(recipe_parser, "fetch_page", fake_fetch)

        def serve(html: str):
            state["html"] = html
            return state

        return serve

    async def _ingested(self, client, fetch_stub):
        fetch_stub(fixture_html("jsonld_simple.html"))
        response = await client.post("/recipes/ingest", json={"url": "https://example.com/chilli"})
        assert response.status_code == 200, response.text
        return response.json()["recipe"]

    async def test_reparse_takes_the_corrected_page(self, auth_client, fetch_stub):
        recipe = await self._ingested(auth_client, fetch_stub)
        assert recipe["servings"] == 4

        fetch_stub(fixture_html("jsonld_simple_corrected.html"))
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        assert response.status_code == 200, response.text
        fresh = response.json()
        assert fresh["servings"] == 6
        assert fresh["prep_minutes"] == 20
        beef = next(line for line in fresh["ingredients"] if line["name"] == "minced beef")
        assert beef["quantity"] == 750
        # The dropped ingredient is gone from the recipe.
        assert not [line for line in fresh["ingredients"] if line["name"] == "red pepper"]

    async def test_the_recipe_keeps_its_identity_and_history(self, auth_client, fetch_stub):
        """Re-parsing into a new row would strand every meal and list line
        pointing at this one."""
        recipe = await self._ingested(auth_client, fetch_stub)
        meal = await create_meal(auth_client, name="Chilli night", recipe_ids=[recipe["id"]])
        plan = await create_plan(auth_client)
        added = await auth_client.post(f"/plans/{plan['id']}/meals", json={"meal_id": meal["id"]})
        plan_meal = next(pm for pm in added.json()["meals"] if pm["meal"]["id"] == meal["id"])
        await auth_client.post(f"/plans/{plan['id']}/meals/{plan_meal['id']}/cooked")

        fetch_stub(fixture_html("jsonld_simple_corrected.html"))
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        fresh = response.json()
        assert fresh["id"] == recipe["id"]
        assert fresh["source_url"] == recipe["source_url"]
        assert fresh["times_cooked"] == 1  # cooked history is not the page's to rewrite

    async def test_the_shopping_list_follows_the_new_ingredients(self, auth_client, fetch_stub):
        recipe = await self._ingested(auth_client, fetch_stub)
        meal = await create_meal(auth_client, name="Chilli night", recipe_ids=[recipe["id"]])
        plan = await create_plan(auth_client)
        await auth_client.post(f"/plans/{plan['id']}/meals", json={"meal_id": meal["id"]})
        before = await get_list(auth_client)
        assert item_by_name(before, "minced beef")["quantity"] == 500
        # "2 x 400g tins" is converted to grams on the way in, so the list
        # carries 800 g rather than a count of tins.
        assert item_by_name(before, "chopped tomatoes")["quantity"] == 800

        fetch_stub(fixture_html("jsonld_simple_corrected.html"))
        await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        shopping_list = await get_list(auth_client)
        assert item_by_name(shopping_list, "minced beef")["quantity"] == 750
        assert item_by_name(shopping_list, "chopped tomatoes")["quantity"] == 1200

    async def test_an_edited_recipe_is_refused_and_left_alone(self, auth_client, fetch_stub):
        recipe = await self._ingested(auth_client, fetch_stub)
        await auth_client.patch(f"/recipes/{recipe['id']}", json={"title": "Dad's chilli"})

        fetch_stub(fixture_html("jsonld_simple_corrected.html"))
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        assert response.status_code == 409
        assert "force" in response.json()["detail"]  # says how to proceed anyway

        after = await auth_client.get(f"/recipes/{recipe['id']}")
        assert after.json()["title"] == "Dad's chilli"
        assert after.json()["servings"] == 4  # nothing from the new page landed

    async def test_force_reparses_an_edited_recipe(self, auth_client, fetch_stub):
        recipe = await self._ingested(auth_client, fetch_stub)
        await auth_client.patch(f"/recipes/{recipe['id']}", json={"title": "Dad's chilli"})

        fetch_stub(fixture_html("jsonld_simple_corrected.html"))
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={"force": True})
        assert response.status_code == 200, response.text
        fresh = response.json()
        assert fresh["title"] == "Best Ever Chilli Con Carne"
        assert fresh["servings"] == 6
        # The stored recipe is the page again, so it is no longer edited here.
        assert fresh["edited"] is False
        assert fresh["parse_source"] == "jsonld"

    @staticmethod
    def _meanwhile(monkeypatch, act) -> None:
        """Have `act` happen while the corrected page is being fetched."""

        async def slow_fetch(url: str) -> str:
            response = await act()
            assert response.is_success, response.text
            return fixture_html("jsonld_simple_corrected.html")

        monkeypatch.setattr(recipe_parser, "fetch_page", slow_fetch)

    async def test_an_edit_saved_during_the_fetch_is_kept(self, auth_client, fetch_stub, monkeypatch):
        recipe = await self._ingested(auth_client, fetch_stub)
        path = f"/recipes/{recipe['id']}"
        self._meanwhile(monkeypatch, lambda: auth_client.patch(path, json={"title": "Dad's chilli"}))

        response = await auth_client.post(f"{path}/reparse", json={})
        assert response.status_code == 409
        assert "force" in response.json()["detail"]

        after = (await auth_client.get(path)).json()
        assert (after["title"], after["edited"]) == ("Dad's chilli", True)
        assert after["servings"] == 4  # nothing from the new page landed

    async def test_force_covers_an_edit_saved_during_the_fetch(self, auth_client, fetch_stub, monkeypatch):
        recipe = await self._ingested(auth_client, fetch_stub)
        path = f"/recipes/{recipe['id']}"
        self._meanwhile(monkeypatch, lambda: auth_client.patch(path, json={"title": "Dad's chilli"}))

        response = await auth_client.post(f"{path}/reparse", json={"force": True})
        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Best Ever Chilli Con Carne"
        assert response.json()["edited"] is False
        # The page as stored, not only as answered.
        assert (await auth_client.get(path)).json() == response.json()

    @pytest.mark.parametrize("force", [False, True])
    async def test_a_recipe_deleted_during_the_fetch_is_a_404(self, auth_client, fetch_stub, monkeypatch, force):
        recipe = await self._ingested(auth_client, fetch_stub)
        path = f"/recipes/{recipe['id']}"
        self._meanwhile(monkeypatch, lambda: auth_client.delete(path))

        response = await auth_client.post(f"{path}/reparse", json={"force": force})
        assert response.status_code == 404
        assert (await auth_client.get("/recipes")).json() == []

    async def test_ingredient_curation_survives(self, auth_client, fetch_stub):
        """Aisle, staple and value tier live on the ingredient, not the recipe
        line, so a re-parse must not cost the household its curation (Q17)."""
        recipe = await self._ingested(auth_client, fetch_stub)
        beef_id = next(line for line in recipe["ingredients"] if line["name"] == "minced beef")["ingredient_id"]
        await auth_client.patch(
            f"/ingredients/{beef_id}",
            json={"value_tier": "premium", "value_note": "the cheap stuff is all fat", "is_staple": True},
        )

        fetch_stub(fixture_html("jsonld_simple_corrected.html"))
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        beef = next(line for line in response.json()["ingredients"] if line["name"] == "minced beef")
        assert beef["ingredient_id"] == beef_id
        assert beef["value_tier"] == "premium"
        assert beef["value_note"] == "the cheap stuff is all fat"

    async def test_a_recipe_with_no_source_url_says_so(self, auth_client):
        recipe = await create_recipe(auth_client)  # entered by hand
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        assert response.status_code == 422
        assert "no source_url" in response.json()["detail"]
        assert "PATCH /recipes" in response.json()["detail"]  # what to do instead

    async def test_a_failed_fetch_leaves_the_recipe_untouched(self, auth_client, fetch_stub, monkeypatch):
        recipe = await self._ingested(auth_client, fetch_stub)

        async def failing_fetch(url: str) -> str:
            raise recipe_parser.RecipeFetchError(
                f"fetching {url} failed with HTTP 403; if you can read the page yourself, "
                "submit the structured recipe via POST /recipes"
            )

        monkeypatch.setattr(recipe_parser, "fetch_page", failing_fetch)
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        assert response.status_code == 422
        after = await auth_client.get(f"/recipes/{recipe['id']}")
        assert after.json()["servings"] == 4
        assert len(after.json()["ingredients"]) == len(recipe["ingredients"])

    async def test_a_page_that_lost_its_jsonld_leaves_the_recipe_untouched(self, auth_client, fetch_stub):
        recipe = await self._ingested(auth_client, fetch_stub)
        fetch_stub(fixture_html("no_jsonld.html"))
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        assert response.status_code == 422
        assert "POST /recipes" in response.json()["detail"]
        after = await auth_client.get(f"/recipes/{recipe['id']}")
        assert after.json()["title"] == "Best Ever Chilli Con Carne"
        assert after.json()["servings"] == 4

    async def test_unknown_recipe_is_a_404(self, auth_client):
        response = await auth_client.post(f"/recipes/{uuid.uuid4()}/reparse", json={})
        assert response.status_code == 404

    async def test_no_database_transaction_is_held_across_the_fetch(
        self, auth_client, request_sessions, fetch_stub, monkeypatch
    ):
        recipe = await self._ingested(auth_client, fetch_stub)
        held: list[bool] = []

        async def fetch(url: str) -> str:
            held.append(request_sessions[-1].in_transaction())
            return fixture_html("jsonld_simple_corrected.html")

        monkeypatch.setattr(recipe_parser, "fetch_page", fetch)
        response = await auth_client.post(f"/recipes/{recipe['id']}/reparse", json={})
        assert response.status_code == 200, response.text
        assert response.json()["servings"] == 6
        assert held == [False]


async def test_a_tag_is_cut_to_what_ingestion_stores(auth_client):
    """The list of tags was capped but each string was not (#261). Fitted
    rather than refused, so a client older than the rule gets no new 422."""
    long_tag = "a very long tag " * 20
    created = await auth_client.post(
        "/recipes", json={"title": "Tagged", "tags": [long_tag, "  ", "quick", "   dinner   "]}
    )
    assert created.status_code == 201, created.text
    assert created.json()["tags"] == [long_tag[:MAX_TAG_LENGTH].rstrip(), "quick", "dinner"]

    updated = await auth_client.patch(f"/recipes/{created.json()['id']}", json={"tags": [long_tag]})
    assert updated.status_code == 200, updated.text
    assert updated.json()["tags"] == [long_tag[:MAX_TAG_LENGTH].rstrip()]
