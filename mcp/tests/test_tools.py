import json
import re
from pathlib import Path

import httpx
import pytest
import respx

from meals_mcp import server

API = "http://testserver"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("MEALS_API_URL", API)
    monkeypatch.setenv("MEALS_API_TOKEN", "meals_test-token")


def _item(name, aisle, aisle_label, display="", checked=False, sources=None, **extra):
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "name": name,
        "aisle": aisle,
        "aisle_label": aisle_label,
        "display": display,
        "checked": checked,
        "excluded": False,
        "sources": sources or [],
        **extra,
    }


class TestShoppingList:
    @respx.mock
    async def test_grouped_by_aisle_with_provenance(self):
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        _item(
                            "onion",
                            "🥬",
                            "Fruit & veg",
                            "×2",
                            sources=[{"meal_name": "Spag bol", "recipe_title": None, "quantity": 2, "ad_hoc": False}],
                        ),
                        _item("minced beef", "🥩", "Meat & fish", "1 kg", checked=True),
                    ],
                    "hidden_staples": 2,
                },
            )
        )
        result = await server.get_shopping_list()
        assert "🥬 Fruit & veg" in result
        assert "onion — ×2  (for: Spag bol)" in result
        assert "✔ minced beef — 1 kg" in result
        assert "2 staples hidden" in result

    @respx.mock
    async def test_empty_list(self):
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(200, json={"items": [], "hidden_staples": 0})
        )
        assert "empty" in await server.get_shopping_list()

    @respx.mock
    async def test_add_to_list_sends_client_id_for_idempotency(self):
        route = respx.post(f"{API}/shopping-list/items").mock(
            return_value=httpx.Response(201, json=_item("milk", "🥛", "Dairy", "2 l"))
        )
        result = await server.add_to_list("milk", 2, "l")
        assert "milk — 2 l" in result
        import json

        sent = json.loads(route.calls.last.request.content)
        assert sent["quantity"] == 2 and sent["unit"] == "l"
        assert len(sent["id"]) == 36  # generated client id → safe retries

    @respx.mock
    async def test_check_off_resolves_by_name(self):
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(
                200, json={"items": [_item("minced beef", "🥩", "Meat & fish", "1 kg")], "hidden_staples": 0}
            )
        )
        patch = respx.patch(f"{API}/shopping-list/items/11111111-1111-1111-1111-111111111111").mock(
            return_value=httpx.Response(200, json=_item("minced beef", "🥩", "Meat & fish", checked=True))
        )
        result = await server.check_off("Minced Beef")
        assert "Checked off minced beef" in result
        assert patch.called

    @respx.mock
    async def test_check_off_unknown_lists_items(self):
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(200, json={"items": [_item("onion", "🥬", "Fruit & veg")], "hidden_staples": 0})
        )
        result = await server.check_off("dragon fruit")
        assert "no list item matching" in result
        assert "onion" in result

    @respx.mock
    async def test_need_staple_marks_and_unmarks(self):
        oil = _item("olive oil", "🍝", "Dry goods & pasta", "500 ml", is_staple=True, staple_needed=False)
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(200, json={"items": [oil], "hidden_staples": 0})
        )
        patch = respx.patch(f"{API}/shopping-list/items/11111111-1111-1111-1111-111111111111").mock(
            return_value=httpx.Response(200, json={**oil, "staple_needed": True})
        )
        result = await server.need_staple("olive oil")
        assert "olive oil — 500 ml added to this shop's list" in result
        import json

        assert json.loads(patch.calls.last.request.content) == {"staple_needed": True}

        undo = await server.need_staple("olive oil", needed=False)
        assert "hidden again" in undo
        assert json.loads(patch.calls.last.request.content) == {"staple_needed": False}

    @respx.mock
    async def test_need_staple_marks_every_line_of_the_staple(self):
        grams = {
            **_item("salt", "🌶️", "Herbs & spices", "9 g", is_staple=True),
            "id": "a" * 8 + "-1111-1111-1111-111111111111",
        }
        taste = {
            **_item("salt", "🌶️", "Herbs & spices", "", is_staple=True),
            "id": "b" * 8 + "-1111-1111-1111-111111111111",
        }
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(200, json={"items": [grams, taste], "hidden_staples": 0})
        )
        first = respx.patch(f"{API}/shopping-list/items/{grams['id']}").mock(
            return_value=httpx.Response(200, json=grams)
        )
        second = respx.patch(f"{API}/shopping-list/items/{taste['id']}").mock(
            return_value=httpx.Response(200, json=taste)
        )
        result = await server.need_staple("salt")
        assert "added to this shop's list" in result
        assert first.called and second.called

    @respx.mock
    async def test_need_staple_rejects_non_staples(self):
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(
                200, json={"items": [_item("milk", "🥛", "Dairy", is_staple=False)], "hidden_staples": 0}
            )
        )
        result = await server.need_staple("milk")
        assert "isn't a staple" in result

    @respx.mock
    async def test_finish_shop_keeps_what_was_not_bought(self):
        """Losing what somebody still needs is the worse mistake, so a blank
        list has to be asked for."""
        clear = respx.post(f"{API}/shopping-list/clear-basket").mock(
            return_value=httpx.Response(200, json={"archived_list_id": "a", "new_list_id": "b", "kept_items": 1})
        )
        assert "New list started with 1 item still to get" in await server.finish_shop()
        assert clear.call_count == 1

    @respx.mock
    async def test_finish_shop_can_start_blank(self):
        archive = respx.post(f"{API}/shopping-list/archive").mock(
            return_value=httpx.Response(200, json={"archived_list_id": "a", "new_list_id": "b", "kept_items": 0})
        )
        assert "blank list started" in await server.finish_shop(keep_unbought=False)
        assert archive.call_count == 1

    @respx.mock
    async def test_add_to_list_flags_hidden_staples(self):
        respx.post(f"{API}/shopping-list/items").mock(
            return_value=httpx.Response(
                201, json=_item("olive oil", "🍝", "Dry goods & pasta", "500 ml", is_staple=True, staple_needed=False)
            )
        )
        result = await server.add_to_list("olive oil", 500, "ml")
        assert "need_staple" in result, "the reply must warn that the staple stays hidden"

    @respx.mock
    async def test_value_advice_shows_at_the_shelf(self):
        respx.get(f"{API}/shopping-list").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        _item(
                            "olive oil",
                            "🍝",
                            "Dry goods & pasta",
                            "500 ml",
                            value_tier="premium",
                            value_note="the cheap stuff goes bitter",
                        ),
                        _item("plain flour", "🍝", "Dry goods & pasta", "1 kg", value_tier="budget"),
                        _item("onion", "🥬", "Fruit & veg", "×2", value_tier="any"),
                    ],
                    "hidden_staples": 0,
                },
            )
        )
        result = await server.get_shopping_list()
        assert "⭐ worth paying up for — the cheap stuff goes bitter" in result
        assert "💷 own-brand is fine" in result
        assert result.rstrip().endswith("onion — ×2"), "untagged items stay unadorned"


def _allowance(resource, limit, used, scope="per household", upgradable=True):
    return {
        "resource": resource,
        "limit": limit,
        "used": used,
        "remaining": None if limit is None or used is None else max(0, limit - used),
        "scope": scope,
        "upgradable": upgradable,
    }


class TestCheckLimits:
    """The tool exists so a bulk import asks before it starts rather than
    stopping half way through."""

    @respx.mock
    async def test_a_server_that_limits_nothing_says_so_in_one_line(self):
        respx.get(f"{API}/limits").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tier": "unlimited",
                    "limited": False,
                    "resources": [_allowance("recipes", None, None, upgradable=False)],
                },
            )
        )
        assert await server.check_limits() == "Nothing is capped here — import as much as you like."

    @respx.mock
    async def test_a_configured_server_that_caps_nothing_for_this_household_reads_the_same(self):
        """A deployment can have numbers set for a tier this household is not
        on, and "the free tier allows 50 recipes" is not an answer to "what am
        I allowed"."""
        respx.get(f"{API}/limits").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tier": "unlimited",
                    "limited": True,
                    "resources": [_allowance("recipes", None, None, upgradable=False)],
                },
            )
        )
        assert await server.check_limits() == "Nothing is capped here — import as much as you like."

    @respx.mock
    async def test_it_reads_back_the_numbers_and_what_is_left(self):
        respx.get(f"{API}/limits").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tier": "free",
                    "limited": True,
                    "resources": [
                        _allowance("recipes", 50, 12),
                        _allowance("ingests_per_month", 20, 3, scope="a month"),
                        _allowance("meal_lines", 50, None, scope="in one meal", upgradable=False),
                        _allowance("plans", None, None, upgradable=False),
                    ],
                },
            )
        )
        result = await server.check_limits()
        assert "This household is on the free tier." in result
        assert "recipes: 12 of 50 used, 38 left" in result
        assert "ingests per month: 3 of 20 used, 17 left" in result
        # No household-wide usage for a per-meal allowance, so it reads as the
        # bound it is.
        assert "meal lines: at most 50 in one meal" in result
        assert "plans" not in result  # unlimited, so nothing to report

    @respx.mock
    async def test_a_spent_allowance_is_called_out_rather_than_left_to_arithmetic(self):
        respx.get(f"{API}/limits").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tier": "free",
                    "limited": True,
                    "resources": [_allowance("recipes", 50, 50), _allowance("members", 1, 1)],
                },
            )
        )
        result = await server.check_limits()
        assert "recipes: 50 of 50 used, 0 left" in result
        assert "Already at the limit for recipes, members" in result

    @respx.mock
    async def test_an_api_error_comes_back_as_the_servers_own_sentence(self):
        respx.get(f"{API}/limits").mock(return_value=httpx.Response(401, json={"detail": "nope"}))
        assert "authentication failed" in await server.check_limits()


class TestValueTier:
    def _ingredient(self, **extra):
        return {
            "id": "22222222-2222-2222-2222-222222222222",
            "name": "olive oil",
            "aisle": "🍝",
            "aisle_label": "Dry goods & pasta",
            "is_staple": True,
            "value_tier": "any",
            "value_tier_label": "No strong opinion",
            "value_note": None,
            **extra,
        }

    @respx.mock
    async def test_sets_tier_and_reason(self):
        respx.get(f"{API}/ingredients").mock(return_value=httpx.Response(200, json=[self._ingredient()]))
        patch = respx.patch(f"{API}/ingredients/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(
                200,
                json=self._ingredient(
                    value_tier="premium",
                    value_tier_label="Worth paying up for",
                    value_note="the cheap stuff goes bitter",
                ),
            )
        )
        result = await server.set_ingredient_value("Olive Oil", "premium", "the cheap stuff goes bitter")
        import json

        sent = json.loads(patch.calls.last.request.content)
        assert sent == {"value_tier": "premium", "value_note": "the cheap stuff goes bitter"}
        assert "⭐ worth paying up for — the cheap stuff goes bitter" in result

    @respx.mock
    async def test_clearing_the_tier_clears_the_reason(self):
        respx.get(f"{API}/ingredients").mock(
            return_value=httpx.Response(200, json=[self._ingredient(value_tier="premium", value_note="stale reason")])
        )
        patch = respx.patch(f"{API}/ingredients/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(200, json=self._ingredient())
        )
        result = await server.set_ingredient_value("olive oil", "any")
        import json

        assert json.loads(patch.calls.last.request.content) == {"value_tier": "any", "value_note": ""}
        assert "no strong opinion" in result

    @respx.mock
    async def test_unknown_ingredient_suggests_near_misses(self):
        """A substring hit is not a match: 'olive oil spray' is a different
        thing to buy, so the tool asks rather than tagging the wrong one."""
        respx.get(f"{API}/ingredients", params={"name": "olive oil"}).mock(return_value=httpx.Response(200, json=[]))
        respx.get(f"{API}/ingredients", params={"search": "olive oil"}).mock(
            return_value=httpx.Response(200, json=[self._ingredient(name="olive oil spray")])
        )
        result = await server.set_ingredient_value("olive oil", "premium")
        assert "olive oil spray" in result

    @respx.mock
    async def test_a_name_the_ingredient_is_filed_under_resolves(self):
        """Names are stored folded, so 'mint leaves' has to find 'mint'."""
        respx.get(f"{API}/ingredients", params={"search": "mint leaves"}).mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get(f"{API}/ingredients", params={"name": "mint leaves"}).mock(
            return_value=httpx.Response(200, json=[self._ingredient(name="mint")])
        )
        patch = respx.patch(f"{API}/ingredients/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(200, json=self._ingredient(name="mint", value_tier="premium"))
        )
        await server.set_ingredient_value("mint leaves", "premium")
        assert patch.called

    @respx.mock
    async def test_invalid_tier_passes_the_api_hint_through(self):
        respx.get(f"{API}/ingredients").mock(return_value=httpx.Response(200, json=[self._ingredient()]))
        respx.patch(f"{API}/ingredients/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(422, json={"detail": "unknown value tier 'posh'; valid tiers: 'premium' ..."})
        )
        assert "valid tiers" in await server.set_ingredient_value("olive oil", "posh")

    @respx.mock
    async def test_list_by_tier(self):
        respx.get(f"{API}/ingredients").mock(
            return_value=httpx.Response(
                200,
                json=[
                    self._ingredient(value_tier="premium", value_note="the cheap stuff goes bitter"),
                    self._ingredient(name="parmesan", value_tier="premium"),
                ],
            )
        )
        result = await server.list_ingredients_by_value("premium")
        assert "olive oil — the cheap stuff goes bitter" in result
        assert "parmesan" in result

    @respx.mock
    async def test_list_by_tier_when_empty_says_how_to_tag(self):
        respx.get(f"{API}/ingredients").mock(return_value=httpx.Response(200, json=[]))
        assert "set_ingredient_value" in await server.list_ingredients_by_value("budget")


class TestRecipes:
    @respx.mock
    async def test_ingest_reports_cache_state(self):
        respx.post(f"{API}/recipes/ingest").mock(
            return_value=httpx.Response(
                200,
                json={
                    "cached": True,
                    "recipe": {
                        "id": "r1",
                        "title": "Chilli",
                        "servings": 4,
                        "prep_minutes": 15,
                        "cook_minutes": 60,
                        "ingredients": [
                            {"name": "minced beef", "display": "500 g"},
                        ],
                    },
                },
            )
        )
        result = await server.ingest_recipe("https://example.com/chilli")
        assert "cached" in result
        assert "Chilli (prep 15m, cook 60m), serves 4" in result
        assert "minced beef — 500 g" in result

    @respx.mock
    async def test_ingest_no_jsonld_passes_hint_through(self):
        respx.post(f"{API}/recipes/ingest").mock(
            return_value=httpx.Response(
                422, json={"detail": "no schema.org/Recipe JSON-LD found ... submit via POST /recipes"}
            )
        )
        result = await server.ingest_recipe("https://example.com/blog")
        assert "API error 422" in result
        assert "POST /recipes" in result

    @respx.mock
    async def test_submit_recipe_marks_ai_source_when_url_present(self):
        route = respx.post(f"{API}/recipes").mock(
            return_value=httpx.Response(201, json={"id": "r2", "title": "Stew", "servings": None})
        )
        await server.submit_recipe(
            "Stew", [{"name": "beef", "quantity": 500, "unit": "g"}], source_url="https://x.com/stew"
        )
        import json

        assert json.loads(route.calls.last.request.content)["parse_source"] == "ai"

    @respx.mock
    async def test_submit_recipe_sends_the_photo(self):
        """Without it a hand-saved recipe shows the 🍳 placeholder in the apps."""
        route = respx.post(f"{API}/recipes").mock(
            return_value=httpx.Response(201, json={"id": "r2", "title": "Stew", "servings": None})
        )
        await server.submit_recipe("Stew", [], image_url=" https://x.com/stew.jpg ")
        assert json.loads(route.calls.last.request.content)["image_url"] == "https://x.com/stew.jpg"

    @respx.mock
    async def test_submit_recipe_sends_a_blank_photo_as_none(self):
        route = respx.post(f"{API}/recipes").mock(
            return_value=httpx.Response(201, json={"id": "r2", "title": "Stew", "servings": None})
        )
        await server.submit_recipe("Stew", [], image_url="")
        assert json.loads(route.calls.last.request.content)["image_url"] is None


def _library_recipe(id: str, title: str, **extra) -> dict:
    return {"id": id, "title": title, "servings": None, "times_cooked": 0, "last_cooked_at": None, **extra}


class TestRecipeUsage:
    @respx.mock
    async def test_list_shows_cooked_counts_and_passes_sort_through(self):
        route = respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(
                200,
                json=[
                    _library_recipe("r1", "Chilli", times_cooked=3, last_cooked_at="2026-07-19T18:00:00Z"),
                    _library_recipe("r2", "Beef wellington"),
                ],
            )
        )
        result = await server.list_recipes(sort="most_cooked")
        assert "cooked 3× (last 2026-07-19)" in result
        assert "never cooked" in result
        assert route.calls.last.request.url.params["sort"] == "most_cooked"

    @respx.mock
    async def test_delete_recipe_resolves_by_title(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Garlic bread")]))
        route = respx.delete(f"{API}/recipes/r1").mock(return_value=httpx.Response(204))
        result = await server.delete_recipe("garlic bread")
        assert "Deleted 'Garlic bread'" in result
        assert route.called

    @respx.mock
    async def test_delete_recipe_in_use_passes_the_409_back(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Garlic bread")]))
        respx.delete(f"{API}/recipes/r1").mock(
            return_value=httpx.Response(409, json={"detail": "recipe is used by one or more meals; remove it first"})
        )
        result = await server.delete_recipe("Garlic bread")
        assert "used by one or more meals" in result

    @respx.mock
    async def test_delete_recipe_unknown_lists_the_library(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Garlic bread")]))
        result = await server.delete_recipe("tiramisu")
        assert "No recipe matching 'tiramisu'" in result
        assert "Garlic bread" in result


class TestRecipeEditing:
    """update_recipe wraps PATCH /recipes/{id}: correct a recipe in place
    rather than delete and resubmit it, which loses its cooked history."""

    def _mock_library(self):
        respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(200, json=[_library_recipe("r1", "Chicken korma", times_cooked=4)])
        )

    def _patched(self, **fields) -> dict:
        return _library_recipe(
            "r1",
            fields.pop("title", "Chicken korma"),
            times_cooked=4,
            edited=True,
            ingredients=[{"name": "chicken thigh", "display": "500 g"}, {"name": "salt", "display": ""}],
            **fields,
        )

    @respx.mock
    async def test_only_the_fields_given_are_sent(self):
        """A key left out of a PATCH is left alone; a None sent as null would clear it."""
        self._mock_library()
        route = respx.patch(f"{API}/recipes/r1").mock(return_value=httpx.Response(200, json=self._patched(servings=4)))
        result = await server.update_recipe("korma", servings=4, cook_minutes=40)
        assert json.loads(route.calls.last.request.content) == {"servings": 4, "cook_minutes": 40}
        assert "Updated (servings, cook_minutes)" in result
        assert "Chicken korma" in result and "cooked 4×" in result

    @respx.mock
    async def test_ingredients_go_whole_in_submit_recipes_shape(self):
        self._mock_library()
        route = respx.patch(f"{API}/recipes/r1").mock(return_value=httpx.Response(200, json=self._patched()))
        lines = [{"name": "chicken thigh", "quantity": 500, "unit": "g"}, {"name": "salt"}]
        result = await server.update_recipe("r1", ingredients=lines, tags=["curry"])
        assert json.loads(route.calls.last.request.content) == {"ingredients": lines, "tags": ["curry"]}
        assert "  - chicken thigh — 500 g" in result
        assert "  - salt" in result
        assert "force=True" in result

    @respx.mock
    async def test_blank_method_and_photo_are_sent_as_null_to_clear_them(self):
        self._mock_library()
        route = respx.patch(f"{API}/recipes/r1").mock(return_value=httpx.Response(200, json=self._patched()))
        await server.update_recipe("Chicken korma", instructions="  ", image_url="")
        assert json.loads(route.calls.last.request.content) == {"instructions": None, "image_url": None}

    @respx.mock
    async def test_no_changes_is_explained_not_sent(self):
        self._mock_library()
        patch = respx.patch(f"{API}/recipes/r1")
        result = await server.update_recipe("korma")
        assert "Nothing to change on 'Chicken korma'" in result
        assert not patch.called

    @respx.mock
    async def test_unknown_recipe_lists_the_library(self):
        self._mock_library()
        result = await server.update_recipe("tiramisu", title="Tiramisu")
        assert "No recipe matching 'tiramisu'" in result
        assert "Chicken korma" in result

    @respx.mock
    async def test_a_refused_unit_passes_the_conversion_hint_back(self):
        self._mock_library()
        respx.patch(f"{API}/recipes/r1").mock(
            return_value=httpx.Response(422, json={"detail": "unit 'cup' is not accepted: 1 cup = 240 ml"})
        )
        result = await server.update_recipe("korma", ingredients=[{"name": "rice", "quantity": 1, "unit": "cup"}])
        assert "API error 422" in result and "240 ml" in result


class TestMealEditing:
    MEALS = [
        {
            "id": "m1",
            "name": "Cottage pie",
            "slot": "dinner",
            "recipes": [{"id": "r1", "title": "Cottage pie"}],
            "loose_ingredients": [{"name": "frozen peas", "quantity": 200, "unit": "g"}],
            "times_cooked": 0,
            "last_cooked_at": None,
        }
    ]

    def _mock_meal_library(self):
        respx.get(f"{API}/meals").mock(return_value=httpx.Response(200, json=self.MEALS))

    @respx.mock
    async def test_add_recipe_by_title_keeps_existing_composition(self):
        import json

        self._mock_meal_library()
        respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(
                200, json=[_library_recipe("r1", "Cottage pie"), _library_recipe("r2", "Garlic bread")]
            )
        )
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "m1",
                    "name": "Cottage pie",
                    "slot": "dinner",
                    "recipes": [{"title": "Cottage pie"}, {"title": "Garlic bread"}],
                    "loose_ingredients": [{"name": "frozen peas"}],
                },
            )
        )
        result = await server.update_meal("cottage pie", add_recipes=["garlic bread"])
        sent = json.loads(route.calls.last.request.content)
        assert [line["recipe_id"] for line in sent["recipes"]] == ["r1", "r2"]
        assert "Garlic bread" in result and "re-synced" in result

    @respx.mock
    async def test_scaling_a_recipe_keeps_the_other_scales(self):
        """Adding or scaling one recipe must not reset another's multiplier."""
        import json

        respx.get(f"{API}/meals").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": "m1",
                        "name": "Curry night",
                        "slot": "dinner",
                        "recipes": [
                            {"id": "r1", "title": "Curry", "scale": 2.0},
                            {"id": "r2", "title": "Rice", "scale": 1.0},
                        ],
                        "loose_ingredients": [],
                    }
                ],
            )
        )
        respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(200, json=[_library_recipe("r1", "Curry"), _library_recipe("r2", "Rice")])
        )
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "m1",
                    "name": "Curry night",
                    "slot": "dinner",
                    "recipes": [{"title": "Curry"}, {"title": "Rice"}],
                    "loose_ingredients": [],
                },
            )
        )
        await server.update_meal("curry night", scale_recipes={"Rice": 3})
        sent = json.loads(route.calls.last.request.content)
        assert {line["recipe_id"]: line["scale"] for line in sent["recipes"]} == {"r1": 2.0, "r2": 3}

    @respx.mock
    async def test_serving_one_recipe_leaves_the_others_on_their_scale(self):
        """'Enough curry for six' goes up as servings for the curry and the
        untouched multiplier for everything else — the API refuses both keys
        on one line, so they must not be mixed per recipe."""
        import json

        respx.get(f"{API}/meals").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": "m1",
                        "name": "Curry night",
                        "slot": "dinner",
                        "recipes": [
                            {"id": "r1", "title": "Curry", "scale": 1.0},
                            {"id": "r2", "title": "Rice", "scale": 2.0},
                        ],
                        "loose_ingredients": [],
                    }
                ],
            )
        )
        respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(200, json=[_library_recipe("r1", "Curry"), _library_recipe("r2", "Rice")])
        )
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "m1",
                    "name": "Curry night",
                    "slot": "dinner",
                    "recipes": [{"title": "Curry"}, {"title": "Rice"}],
                    "loose_ingredients": [],
                },
            )
        )
        await server.update_meal("curry night", recipe_servings={"Curry": 6})
        sent = json.loads(route.calls.last.request.content)
        lines = {line["recipe_id"]: line for line in sent["recipes"]}
        assert lines["r1"] == {"recipe_id": "r1", "servings": 6}
        assert lines["r2"] == {"recipe_id": "r2", "scale": 2.0}

    @respx.mock
    async def test_remove_loose_ingredient_by_name(self):
        import json

        self._mock_meal_library()
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={"id": "m1", "name": "Cottage pie", "slot": "dinner", "recipes": [], "loose_ingredients": []},
            )
        )
        result = await server.update_meal("Cottage pie", remove_loose_ingredients=["Frozen peas"])
        assert json.loads(route.calls.last.request.content)["loose_ingredients"] == []
        assert "no sides" in result

    @respx.mock
    async def test_rename_and_reslot_only_sends_those_fields(self):
        import json

        self._mock_meal_library()
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "m1",
                    "name": "Cottage pie with peas",
                    "slot": "lunch",
                    "recipes": [],
                    "loose_ingredients": [],
                },
            )
        )
        await server.update_meal("Cottage pie", new_name="Cottage pie with peas", slot="lunch")
        body = json.loads(route.calls.last.request.content)
        assert body == {"name": "Cottage pie with peas", "slot": "lunch"}

    @respx.mock
    async def test_slots_are_sent_whole_and_read_back(self):
        import json

        self._mock_meal_library()
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "m1",
                    "name": "Cottage pie",
                    "slot": "lunch",
                    "slots": ["lunch", "dinner"],
                    "recipes": [],
                    "loose_ingredients": [],
                },
            )
        )
        result = await server.update_meal("Cottage pie", slots=["lunch", "dinner"], slot="breakfast")
        assert json.loads(route.calls.last.request.content) == {"slots": ["lunch", "dinner"]}
        assert "(lunch or dinner)" in result

    @respx.mock
    async def test_create_meal_with_slots_sends_no_slot(self):
        import json

        route = respx.post(f"{API}/meals").mock(
            return_value=httpx.Response(
                201, json={"id": "m2", "name": "Omelette", "slot": "breakfast", "slots": ["breakfast", "lunch"]}
            )
        )
        result = await server.create_meal("Omelette", slots=["breakfast", "lunch"])
        body = json.loads(route.calls.last.request.content)
        assert body["slots"] == ["breakfast", "lunch"] and "slot" not in body
        assert "Omelette (breakfast or lunch)" in result

    @respx.mock
    async def test_no_changes_is_explained_not_sent(self):
        self._mock_meal_library()
        patch = respx.patch(f"{API}/meals/m1")
        result = await server.update_meal("Cottage pie")
        assert "Nothing to change" in result
        assert not patch.called

    @respx.mock
    async def test_unknown_meal_lists_the_library(self):
        self._mock_meal_library()
        result = await server.update_meal("lasagne", new_name="x")
        assert "No meal matching 'lasagne'" in result
        assert "Cottage pie" in result

    @respx.mock
    async def test_delete_meal(self):
        self._mock_meal_library()
        route = respx.delete(f"{API}/meals/m1").mock(return_value=httpx.Response(204))
        result = await server.delete_meal("cottage pie")
        assert "Deleted 'Cottage pie'" in result
        assert route.called


class TestMealsFromTheFreezer:
    FREEZER = {
        "items": [
            {"id": "f1", "label": "Mango Chicken", "portions": 2, "frozen_on": "2026-10-02"},
            {"id": "f2", "label": "Italian Beef Sandwich", "portions": 4, "frozen_on": "2026-10-25"},
        ],
        "total_portions": 6,
    }

    @respx.mock
    async def test_create_meal_names_the_batch(self):
        respx.get(f"{API}/freezer").mock(return_value=httpx.Response(200, json=self.FREEZER))
        route = respx.post(f"{API}/meals").mock(
            return_value=httpx.Response(
                201,
                json={
                    "id": "m9",
                    "name": "Mango chicken with rice",
                    "slot": "dinner",
                    "slots": ["dinner"],
                    "from_freezer": [{"freezer_item_id": "f1", "label": "Mango Chicken", "portions": 2}],
                },
            )
        )
        result = await server.create_meal(
            "Mango chicken with rice",
            loose_ingredients=[{"name": "basmati rice", "quantity": 150, "unit": "g"}],
            from_freezer={"mango": 2},
        )
        body = json.loads(route.calls.last.request.content)
        assert body["from_freezer"] == [{"freezer_item_id": "f1", "portions": 2}]
        assert "from the freezer: Mango Chicken ×2" in result

    @respx.mock
    async def test_unknown_batch_lists_the_freezer_and_sends_nothing(self):
        respx.get(f"{API}/freezer").mock(return_value=httpx.Response(200, json=self.FREEZER))
        route = respx.post(f"{API}/meals")
        result = await server.create_meal("Lasagne night", from_freezer={"lasagne": 1})
        assert "No single freezer batch matches 'lasagne'" in result
        assert "Mango Chicken" in result
        assert not route.called

    @respx.mock
    async def test_portions_come_oldest_first_and_spill_over(self):
        stock = {
            "items": [
                {"id": "c1", "label": "Chilli", "portions": 1, "frozen_on": "2026-09-01"},
                {"id": "c2", "label": "Chilli", "portions": 3, "frozen_on": "2026-10-01"},
            ],
            "total_portions": 4,
        }
        respx.get(f"{API}/freezer").mock(return_value=httpx.Response(200, json=stock))
        route = respx.post(f"{API}/meals").mock(
            return_value=httpx.Response(201, json={"id": "m", "name": "Chilli night", "slot": "dinner"})
        )
        await server.create_meal("Chilli night", from_freezer={"chilli": 2})
        body = json.loads(route.calls.last.request.content)
        assert body["from_freezer"] == [
            {"freezer_item_id": "c1", "portions": 1},
            {"freezer_item_id": "c2", "portions": 1},
        ]
        result = await server.create_meal("Chilli feast", from_freezer={"chilli": 5})
        assert "Only 4 portions of Chilli" in result
        assert route.call_count == 1

    @respx.mock
    async def test_update_keeps_an_eaten_up_line(self):
        respx.get(f"{API}/meals").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": "m1",
                        "name": "Freezer night",
                        "slot": "dinner",
                        "recipes": [],
                        "loose_ingredients": [],
                        "from_freezer": [{"freezer_item_id": None, "label": "Chilli", "portions": 1}],
                    }
                ],
            )
        )
        respx.get(f"{API}/freezer").mock(return_value=httpx.Response(200, json=self.FREEZER))
        route = respx.patch(f"{API}/meals/m1").mock(
            return_value=httpx.Response(
                200,
                json={"id": "m1", "name": "Freezer night", "slot": "dinner", "recipes": [], "loose_ingredients": []},
            )
        )
        await server.update_meal("Freezer night", add_from_freezer={"mango chicken": 1})
        assert json.loads(route.calls.last.request.content)["from_freezer"] == [
            {"label": "Chilli", "portions": 1},
            {"freezer_item_id": "f1", "portions": 1},
        ]

    @respx.mock
    async def test_get_plan_shows_the_freezer_portions(self):
        respx.get(f"{API}/plans/current").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "p1",
                    "label": "This week",
                    "meals": [
                        {
                            "id": "pm1",
                            "cooked_at": None,
                            "meal": {
                                "name": "Mango chicken with rice",
                                "slot": "dinner",
                                "recipes": [],
                                "from_freezer": [{"freezer_item_id": "f1", "label": "Mango Chicken", "portions": 2}],
                            },
                        }
                    ],
                },
            )
        )
        result = await server.get_plan()
        assert "Mango chicken with rice (🧊 Mango Chicken ×2)" in result


class TestPlan:
    @respx.mock
    async def test_get_plan_groups_by_slot(self):
        respx.get(f"{API}/plans/current").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "p1",
                    "label": "w/c 20 July",
                    "meals": [
                        {
                            "id": "pm1",
                            "cooked_at": None,
                            "meal": {
                                "name": "Spag bol",
                                "slot": "dinner",
                                "recipes": [{"title": "Spaghetti Bolognese", "prep_minutes": 15, "cook_minutes": 45}],
                            },
                        },
                        {
                            "id": "pm2",
                            "cooked_at": "2026-07-21T19:00:00Z",
                            "meal": {"name": "Caesar wraps", "slot": "lunch", "recipes": []},
                        },
                        {
                            "id": "pm3",
                            "cooked_at": None,
                            "meal": {"name": "Soup", "slot": "lunch", "slots": ["lunch", "dinner"], "recipes": []},
                        },
                    ],
                },
            )
        )
        result = await server.get_plan()
        assert "Plan: w/c 20 July" in result
        assert "Dinner:" in result and "Lunch:" in result
        assert "Spag bol (Spaghetti Bolognese, 60 min)" in result  # options with cook times
        assert "Caesar wraps ✔ cooked" in result
        assert "Lunch or dinner:\n  - Soup" in result

    @respx.mock
    async def test_remove_meal_by_name_suggests_on_miss(self):
        respx.get(f"{API}/plans/current").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "p1",
                    "label": "w/c",
                    "meals": [
                        {"id": "pm1", "cooked_at": None, "meal": {"name": "Burgers", "slot": "dinner", "recipes": []}}
                    ],
                },
            )
        )
        delete = respx.delete(f"{API}/plans/p1/meals/pm1").mock(return_value=httpx.Response(200, json={"meals": []}))
        miss = await server.remove_meal_from_plan("tacos")
        assert "No meal called 'tacos'" in miss
        assert "Burgers" in miss

        hit = await server.remove_meal_from_plan("burgers")
        assert "Removed 'Burgers'" in hit
        assert delete.called


class TestAuthErrors:
    @respx.mock
    async def test_401_explains_token_setup(self):
        respx.get(f"{API}/plans/current").mock(return_value=httpx.Response(401, json={"detail": "nope"}))
        result = await server.get_plan()
        assert "MEALS_API_TOKEN" in result


class TestPlaybookVersion:
    """The instructions ship on every connection, so they are how an assistant
    learns its installed (never self-updating) skill snapshot has gone stale."""

    def test_matches_the_stamp_in_the_skill(self):
        skill = Path(__file__).resolve().parents[2] / "skill" / "SKILL.md"
        stamped = re.search(r"<!--\s*playbook-version:\s*(\d+)\s*-->", skill.read_text(encoding="utf-8"))
        assert stamped, "SKILL.md lost its playbook-version stamp"
        assert int(stamped.group(1)) == server.PLAYBOOK_VERSION, (
            "bump PLAYBOOK_VERSION, both skill/*.md stamps, and the digest pinned in "
            "backend/tests/integration/test_misc.py together"
        )

    def test_instructions_announce_the_version_and_the_fix(self):
        instructions = server.mcp.instructions or ""
        assert f"Playbook v{server.PLAYBOOK_VERSION}" in instructions
        assert "/skill" in instructions


class TestDuplicateIngredients:
    """Finding and folding same-food-two-names rows (decision Q21)."""

    def _ingredient(self, name: str, ingredient_id: str):
        return {
            "id": ingredient_id,
            "name": name,
            "aisle": "🥬",
            "aisle_label": "Fruit & veg",
            "is_staple": False,
            "value_tier": "any",
            "value_tier_label": "No strong opinion",
            "value_note": None,
        }

    @respx.mock
    async def test_reports_groups_and_unfolded_names(self):
        respx.get(f"{API}/ingredients/duplicates").mock(
            return_value=httpx.Response(
                200,
                json={
                    "groups": [
                        {
                            "canonical_name": "garlic",
                            "keeper": self._ingredient("garlic", "1" * 32),
                            "duplicates": [self._ingredient("garlic cloves", "2" * 32)],
                        }
                    ],
                    "unfolded": [{"ingredient": self._ingredient("mint leaves", "3" * 32), "canonical_name": "mint"}],
                },
            )
        )
        result = await server.find_duplicate_ingredients()
        assert "'garlic' ← 'garlic cloves'" in result
        assert "'mint leaves' would now be filed as 'mint'" in result

    @respx.mock
    async def test_says_so_when_the_catalogue_is_clean(self):
        respx.get(f"{API}/ingredients/duplicates").mock(
            return_value=httpx.Response(200, json={"groups": [], "unfolded": []})
        )
        assert "No duplicate ingredients" in await server.find_duplicate_ingredients()

    @respx.mock
    async def test_merge_resolves_names_then_folds(self):
        """The API folds a `name=` lookup, so "garlic cloves" resolves to the
        keeper there; the stored row is found by its exact name first."""
        keeper = self._ingredient("garlic", "1" * 32)
        respx.post(f"{API}/ingredients").mock(return_value=httpx.Response(201, json=keeper))
        respx.get(f"{API}/ingredients", params={"search": "garlic cloves"}).mock(
            return_value=httpx.Response(200, json=[self._ingredient("garlic cloves", "2" * 32)])
        )
        folded = respx.get(f"{API}/ingredients", params={"name": "garlic cloves"}).mock(
            return_value=httpx.Response(200, json=[keeper])
        )
        merge = respx.post(f"{API}/ingredients/{'1' * 32}/merge").mock(
            return_value=httpx.Response(200, json={"ingredient": keeper, "merged": 1})
        )
        result = await server.merge_ingredients("garlic", ["garlic cloves"])
        assert json.loads(merge.calls.last.request.content) == {"duplicate_ids": ["2" * 32]}
        assert "Merged 1 into 'garlic'" in result
        assert not folded.called

    @respx.mock
    async def test_renames_a_row_the_report_calls_unfolded(self):
        """Production, after #168: "soft goat' cheese" folds to the name it is
        being renamed to, so the folded lookup alone found only the keeper and
        answered "Nothing to merge"."""
        keeper = self._ingredient("soft goat's cheese", "1" * 32)
        respx.post(f"{API}/ingredients").mock(return_value=httpx.Response(201, json=keeper))
        respx.get(f"{API}/ingredients", params={"search": "soft goat' cheese"}).mock(
            return_value=httpx.Response(200, json=[self._ingredient("soft goat' cheese", "2" * 32)])
        )
        respx.get(f"{API}/ingredients", params={"name": "soft goat' cheese"}).mock(
            return_value=httpx.Response(200, json=[keeper])
        )
        merge = respx.post(f"{API}/ingredients/{'1' * 32}/merge").mock(
            return_value=httpx.Response(200, json={"ingredient": keeper, "merged": 1})
        )
        result = await server.merge_ingredients("soft goat's cheese", ["soft goat' cheese"])
        assert json.loads(merge.calls.last.request.content) == {"duplicate_ids": ["2" * 32]}
        assert "Merged 1" in result

    @respx.mock
    async def test_merging_a_name_into_itself_says_so_without_calling_merge(self):
        keeper = self._ingredient("garlic", "1" * 32)
        respx.post(f"{API}/ingredients").mock(return_value=httpx.Response(201, json=keeper))
        respx.get(f"{API}/ingredients", params={"search": "garlic cloves"}).mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get(f"{API}/ingredients", params={"name": "garlic cloves"}).mock(
            return_value=httpx.Response(200, json=[keeper])
        )
        result = await server.merge_ingredients("garlic", ["garlic cloves"])
        assert "Nothing to merge" in result


class TestDeleteIngredient:
    """Removing the junk rows a bad parse leaves behind (decision Q22)."""

    _junk = {"id": "9" * 32, "name": "/3½oz vermicelli rice noodles"}

    @respx.mock
    async def test_deletes_by_name(self):
        respx.get(f"{API}/ingredients", params={"search": self._junk["name"]}).mock(
            return_value=httpx.Response(200, json=[self._junk])
        )
        delete = respx.delete(f"{API}/ingredients/{self._junk['id']}").mock(return_value=httpx.Response(204))
        result = await server.delete_ingredient(self._junk["name"])
        assert delete.called
        assert "Deleted '/3½oz vermicelli rice noodles'" in result

    @respx.mock
    async def test_still_referenced_passes_the_409_back(self):
        respx.get(f"{API}/ingredients", params={"search": self._junk["name"]}).mock(
            return_value=httpx.Response(200, json=[self._junk])
        )
        respx.delete(f"{API}/ingredients/{self._junk['id']}").mock(
            return_value=httpx.Response(
                409, json={"detail": "still referenced by 1 recipe line(s). POST /ingredients/{keeper_id}/merge"}
            )
        )
        result = await server.delete_ingredient(self._junk["name"])
        assert "still referenced" in result
        assert "merge" in result  # the API's what-to-do-instead reaches the assistant

    @respx.mock
    async def test_unknown_ingredient_lists_similar(self):
        respx.get(f"{API}/ingredients", params={"name": "unobtainium"}).mock(return_value=httpx.Response(200, json=[]))
        respx.get(f"{API}/ingredients", params={"search": "unobtainium"}).mock(
            return_value=httpx.Response(200, json=[])
        )
        result = await server.delete_ingredient("unobtainium")
        assert "No ingredient 'unobtainium'" in result


class TestSupermarkets:
    """Per-store aisle walking orders: list, switch, save."""

    def _market(self, name, market_id="22222222-2222-2222-2222-222222222222", active=False, order=None):
        return {
            "id": market_id,
            "name": name,
            "aisle_order": order or ["🧊", "🥤", "🥬"],
            "is_active": active,
            "created_at": "2026-08-03T09:00:00",
        }

    @respx.mock
    async def test_list_shows_orders_and_the_active_store(self):
        respx.get(f"{API}/supermarkets").mock(
            return_value=httpx.Response(200, json=[self._market("Big Tesco", active=True), self._market("Aldi")])
        )
        result = await server.list_supermarkets()
        assert "Big Tesco: 🧊 🥤 🥬  ← active" in result
        assert "Aldi" in result

    @respx.mock
    async def test_list_explains_the_default_when_nothing_saved(self):
        respx.get(f"{API}/supermarkets").mock(return_value=httpx.Response(200, json=[]))
        result = await server.list_supermarkets()
        assert "default store-walking order" in result and "save_supermarket" in result

    @respx.mock
    async def test_switch_resolves_by_name(self):
        respx.get(f"{API}/supermarkets").mock(return_value=httpx.Response(200, json=[self._market("Big Tesco")]))
        patch = respx.patch(f"{API}/supermarkets/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(200, json=self._market("Big Tesco", active=True))
        )
        result = await server.switch_supermarket("big tesco")
        assert "sorts for Big Tesco" in result
        assert json.loads(patch.calls.last.request.content) == {"is_active": True}

    @respx.mock
    async def test_switch_to_default_deactivates_the_active_store(self):
        respx.get(f"{API}/supermarkets").mock(
            return_value=httpx.Response(200, json=[self._market("Big Tesco", active=True)])
        )
        patch = respx.patch(f"{API}/supermarkets/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(200, json=self._market("Big Tesco"))
        )
        result = await server.switch_supermarket("default")
        assert "default store-walking order" in result
        assert json.loads(patch.calls.last.request.content) == {"is_active": False}

    @respx.mock
    async def test_switch_miss_lists_the_saved_stores(self):
        respx.get(f"{API}/supermarkets").mock(return_value=httpx.Response(200, json=[self._market("Big Tesco")]))
        result = await server.switch_supermarket("Lidl")
        assert "No supermarket called 'Lidl'" in result and "Big Tesco" in result

    @respx.mock
    async def test_save_creates_when_new_and_activates_by_default(self):
        respx.get(f"{API}/supermarkets").mock(return_value=httpx.Response(200, json=[]))
        post = respx.post(f"{API}/supermarkets").mock(
            return_value=httpx.Response(201, json=self._market("Aldi", active=True, order=["🧊", "🥤", "🥬", "🍞"]))
        )
        result = await server.save_supermarket("Aldi", ["🧊", "🥤"])
        assert "Aldi saved: 🧊 🥤 🥬 🍞" in result and "sorts for it" in result
        sent = json.loads(post.calls.last.request.content)
        assert sent == {"name": "Aldi", "aisle_order": ["🧊", "🥤"], "is_active": True}

    @respx.mock
    async def test_save_updates_the_existing_store_by_name(self):
        respx.get(f"{API}/supermarkets").mock(return_value=httpx.Response(200, json=[self._market("Aldi")]))
        patch = respx.patch(f"{API}/supermarkets/22222222-2222-2222-2222-222222222222").mock(
            return_value=httpx.Response(200, json=self._market("Aldi", active=True))
        )
        result = await server.save_supermarket("aldi", ["🧊", "🥤", "🥬"])
        assert "Aldi updated" in result
        sent = json.loads(patch.calls.last.request.content)
        assert sent == {"aisle_order": ["🧊", "🥤", "🥬"], "is_active": True}

    @respx.mock
    async def test_save_passes_the_apis_validation_detail_back(self):
        respx.get(f"{API}/supermarkets").mock(return_value=httpx.Response(200, json=[]))
        respx.post(f"{API}/supermarkets").mock(
            return_value=httpx.Response(422, json={"detail": "unknown aisle(s) 🧀; valid aisles: 🥬 🍞"})
        )
        result = await server.save_supermarket("Aldi", ["🧀"])
        assert "unknown aisle(s) 🧀" in result


class TestRecipeImage:
    """Setting a photo on a recipe that's already in the library."""

    @respx.mock
    async def test_resolves_by_title_and_patches_only_the_photo(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        route = respx.patch(f"{API}/recipes/r1").mock(
            return_value=httpx.Response(
                200, json=_library_recipe("r1", "Chilli", image_url="https://x.com/chilli.jpg", ingredients=[])
            )
        )
        result = await server.set_recipe_image("chilli", "https://x.com/chilli.jpg")
        # Only the key being changed: PATCH leaves an absent field alone.
        assert json.loads(route.calls.last.request.content) == {"image_url": "https://x.com/chilli.jpg"}
        assert "Photo set on 'Chilli'" in result

    @respx.mock
    async def test_an_empty_url_removes_the_photo_with_an_explicit_null(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        route = respx.patch(f"{API}/recipes/r1").mock(
            return_value=httpx.Response(200, json=_library_recipe("r1", "Chilli", image_url=None, ingredients=[]))
        )
        result = await server.set_recipe_image("r1", " ")
        assert json.loads(route.calls.last.request.content) == {"image_url": None}
        assert "Removed the photo" in result

    @respx.mock
    async def test_unknown_recipe_lists_the_library(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        result = await server.set_recipe_image("tiramisu", "https://x.com/t.jpg")
        assert "No recipe matching 'tiramisu'" in result
        assert "Chilli" in result

    @respx.mock
    async def test_a_refusal_reaches_the_assistant(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        respx.patch(f"{API}/recipes/r1").mock(
            return_value=httpx.Response(422, json={"detail": "image_url: String should have at most 1000 characters"})
        )
        result = await server.set_recipe_image("chilli", "https://x.com/" + "a" * 1000)
        assert "API error 422" in result
        assert "1000 characters" in result


class TestReparse:
    """Re-reading a recipe from its source page (issue #54)."""

    @respx.mock
    async def test_resolves_by_title_and_reports_the_new_lines(self):
        import json

        respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli con carne")])
        )
        route = respx.post(f"{API}/recipes/r1/reparse").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "r1",
                    "title": "Chilli con carne",
                    "servings": 6,
                    "times_cooked": 2,
                    "last_cooked_at": None,
                    "ingredients": [{"name": "minced beef", "display": "750 g"}],
                },
            )
        )
        result = await server.reparse_recipe("chilli")
        assert json.loads(route.calls.last.request.content) == {"force": False}
        assert "minced beef — 750 g" in result
        assert "serves 6" in result

    @respx.mock
    async def test_force_is_passed_through(self):
        import json

        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        route = respx.post(f"{API}/recipes/r1/reparse").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "r1",
                    "title": "Chilli",
                    "servings": None,
                    "times_cooked": 0,
                    "last_cooked_at": None,
                    "ingredients": [],
                },
            )
        )
        await server.reparse_recipe("chilli", force=True)
        assert json.loads(route.calls.last.request.content) == {"force": True}

    @respx.mock
    async def test_the_edited_recipe_refusal_reaches_the_assistant(self):
        """The 409 explains itself and says how to proceed — don't swallow it."""
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        respx.post(f"{API}/recipes/r1/reparse").mock(
            return_value=httpx.Response(
                409,
                json={"detail": "'Chilli' has been edited here, ... send {\"force\": true} to re-parse anyway."},
            )
        )
        result = await server.reparse_recipe("chilli")
        assert "edited here" in result
        assert "force" in result


class TestUndoCooked:
    """Un-cook (issue #51) — reachable by an assistant, since 'no, not that
    one' arrives in conversation more often than in the app."""

    def _plan(self):
        return {
            "id": "p1",
            "label": "w/c 17 Aug",
            "meals": [{"id": "pm1", "cooked_at": "2026-08-17T18:00:00Z", "meal": {"id": "m1", "name": "Spag bol"}}],
        }

    @respx.mock
    async def test_undo_resolves_the_meal_and_deletes_the_cooking(self):
        respx.get(f"{API}/plans/current").mock(return_value=httpx.Response(200, json=self._plan()))
        route = respx.delete(f"{API}/plans/p1/meals/pm1/cooked").mock(
            return_value=httpx.Response(200, json=self._plan())
        )
        result = await server.undo_meal_cooked("spag bol")
        assert route.called
        assert "no longer marked cooked" in result

    @respx.mock
    async def test_unknown_meal_lists_what_is_on_the_plan(self):
        respx.get(f"{API}/plans/current").mock(return_value=httpx.Response(200, json=self._plan()))
        result = await server.undo_meal_cooked("lasagne")
        assert "No meal called 'lasagne'" in result
        assert "Spag bol" in result


def _batch(label, portions, frozen_on, item_id, **extra):
    return {
        "id": item_id,
        "label": label,
        "portions": portions,
        "frozen_on": frozen_on,
        "note": None,
        "meal_id": None,
        "recipe_id": None,
        **extra,
    }


CHILLI_OLD = "aaaaaaaa-0000-0000-0000-000000000001"
CHILLI_NEW = "aaaaaaaa-0000-0000-0000-000000000002"
STOCK = "aaaaaaaa-0000-0000-0000-000000000003"


def _freezer(*items):
    return {"items": list(items), "total_portions": sum(item["portions"] for item in items)}


class TestFreezer:
    @respx.mock
    async def test_reads_back_oldest_first_with_the_total(self):
        respx.get(f"{API}/freezer").mock(
            return_value=httpx.Response(
                200,
                json=_freezer(
                    _batch("Chilli", 4, "2026-08-01", CHILLI_OLD, meal_id="m1", note="the spicy batch"),
                    _batch("chicken stock", 1, "2026-08-20", STOCK),
                ),
            )
        )
        result = await server.get_freezer()
        assert result.index("Chilli: 4 portions, frozen 2026-08-01 — the spicy batch") < result.index("chicken stock")
        assert "chicken stock: 1 portion, frozen 2026-08-20 (free text)" in result
        assert "5 portions in 2 batches" in result

    @respx.mock
    async def test_an_empty_freezer_says_how_to_fill_it(self):
        respx.get(f"{API}/freezer").mock(return_value=httpx.Response(200, json=_freezer()))
        assert "add_to_freezer" in await server.get_freezer()

    @respx.mock
    async def test_adding_links_an_exact_meal_name(self):
        respx.get(f"{API}/meals").mock(return_value=httpx.Response(200, json=[{"id": "m1", "name": "Chilli"}]))
        respx.get(f"{API}/recipes").mock(
            return_value=httpx.Response(200, json=[{"id": "r1", "title": "Chilli con carne"}])
        )
        posted = respx.post(f"{API}/freezer").mock(
            return_value=httpx.Response(
                201, json=_batch("Chilli", 4, "2026-09-03", CHILLI_OLD, meal_id="m1", note="the spicy batch")
            )
        )
        result = await server.add_to_freezer("chilli", 4, note="the spicy batch")
        body = json.loads(posted.calls.last.request.content)
        assert body == {"portions": 4, "note": "the spicy batch", "meal_id": "m1"}
        assert "linked to the meal 'Chilli'" in result
        assert "4 portions" in result

    @respx.mock
    async def test_a_unique_partial_match_links_a_recipe(self):
        respx.get(f"{API}/meals").mock(return_value=httpx.Response(200, json=[]))
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[{"id": "r1", "title": "Tarka dhal"}]))
        posted = respx.post(f"{API}/freezer").mock(
            return_value=httpx.Response(201, json=_batch("Tarka dhal", 2, "2026-09-03", STOCK, recipe_id="r1"))
        )
        result = await server.add_to_freezer("dhal", 2, frozen_on="2026-09-03")
        assert json.loads(posted.calls.last.request.content) == {
            "portions": 2,
            "frozen_on": "2026-09-03",
            "recipe_id": "r1",
        }
        assert "linked to the recipe 'Tarka dhal'" in result

    @respx.mock
    async def test_no_match_is_free_text_not_an_error(self):
        respx.get(f"{API}/meals").mock(return_value=httpx.Response(200, json=[{"id": "m1", "name": "Chilli"}]))
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[]))
        posted = respx.post(f"{API}/freezer").mock(
            return_value=httpx.Response(201, json=_batch("Mum's lasagne", 1, "2026-09-03", STOCK))
        )
        result = await server.add_to_freezer("Mum's lasagne")
        assert json.loads(posted.calls.last.request.content) == {"portions": 1, "label": "Mum's lasagne"}
        assert "free text" in result

    @respx.mock
    async def test_as_text_skips_the_lookup(self):
        meals = respx.get(f"{API}/meals")
        posted = respx.post(f"{API}/freezer").mock(
            return_value=httpx.Response(201, json=_batch("chilli", 1, "2026-09-03", STOCK))
        )
        await server.add_to_freezer("chilli", as_text=True)
        assert not meals.called
        assert json.loads(posted.calls.last.request.content) == {"portions": 1, "label": "chilli"}

    @respx.mock
    async def test_taking_spills_from_the_oldest_batch_into_the_next(self):
        respx.get(f"{API}/freezer").mock(
            return_value=httpx.Response(
                200,
                json=_freezer(
                    _batch("Chilli", 1, "2026-08-01", CHILLI_OLD),
                    _batch("Chilli", 4, "2026-08-20", CHILLI_NEW),
                    _batch("chicken stock", 1, "2026-08-20", STOCK),
                ),
            )
        )
        old = respx.post(f"{API}/freezer/{CHILLI_OLD}/take").mock(
            return_value=httpx.Response(200, json=_batch("Chilli", 0, "2026-08-01", CHILLI_OLD))
        )
        new = respx.post(f"{API}/freezer/{CHILLI_NEW}/take").mock(
            return_value=httpx.Response(200, json=_batch("Chilli", 3, "2026-08-20", CHILLI_NEW))
        )
        result = await server.take_from_freezer("chilli", 2)
        assert json.loads(old.calls.last.request.content) == {"portions": 1}
        assert json.loads(new.calls.last.request.content) == {"portions": 1}
        assert result == "Took 2 portions of Chilli; 3 left in the freezer."

    @respx.mock
    async def test_the_last_portion_says_so(self):
        respx.get(f"{API}/freezer").mock(
            return_value=httpx.Response(200, json=_freezer(_batch("chicken stock", 1, "2026-08-20", STOCK)))
        )
        respx.post(f"{API}/freezer/{STOCK}/take").mock(
            return_value=httpx.Response(200, json=_batch("chicken stock", 0, "2026-08-20", STOCK))
        )
        result = await server.take_from_freezer("stock")
        assert result.startswith("That was the last of the chicken stock")

    @respx.mock
    async def test_all_of_it_removes_every_batch(self):
        respx.get(f"{API}/freezer").mock(
            return_value=httpx.Response(
                200,
                json=_freezer(
                    _batch("Chilli", 1, "2026-08-01", CHILLI_OLD), _batch("Chilli", 4, "2026-08-20", CHILLI_NEW)
                ),
            )
        )
        gone_old = respx.delete(f"{API}/freezer/{CHILLI_OLD}").mock(return_value=httpx.Response(204))
        gone_new = respx.delete(f"{API}/freezer/{CHILLI_NEW}").mock(return_value=httpx.Response(204))
        result = await server.take_from_freezer("Chilli", all_of_it=True)
        assert gone_old.called and gone_new.called
        assert "5 portions gone" in result

    @respx.mock
    async def test_an_unknown_name_lists_what_is_there(self):
        respx.get(f"{API}/freezer").mock(
            return_value=httpx.Response(200, json=_freezer(_batch("Chilli", 1, "2026-08-01", CHILLI_OLD)))
        )
        result = await server.take_from_freezer("lasagne")
        assert "Nothing called 'lasagne'" in result and "Chilli" in result

    @respx.mock
    async def test_nothing_or_a_blank_name_is_refused_before_any_call(self):
        freezer = respx.get(f"{API}/freezer")
        meals = respx.get(f"{API}/meals")
        assert "at least 1" in await server.take_from_freezer("chilli", portions=0)
        assert "at least 1" in await server.take_from_freezer("chilli", portions=-2)
        assert "which batch" in await server.take_from_freezer("   ")
        assert "at least 1" in await server.add_to_freezer("chilli", portions=0)
        assert "what went in" in await server.add_to_freezer("  ")
        assert not freezer.called and not meals.called


class TestCookSteps:
    RECIPE = {
        "id": "r1",
        "title": "Chilli",
        "instructions": "1. Melt the butter.",
        "ingredients": [{"name": "butter", "display": "50 g", "ingredient_id": "i1"}],
        "steps_fingerprint": "abc123",
        "steps_source": "matched",
        "steps_outdated": False,
        "steps": [
            {
                "number": 1,
                "section": None,
                "text": "Melt the butter.",
                "spoken": "Melt the butter.",
                "ingredients": [{"ingredient_id": "i1", "name": "butter", "amount": "50 g"}],
            }
        ],
    }

    @respx.mock
    async def test_reading_shows_what_annotating_needs(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        respx.get(f"{API}/recipes/r1").mock(return_value=httpx.Response(200, json=self.RECIPE))
        result = await server.get_cook_steps("chilli")
        assert "steps_fingerprint=abc123" in result
        assert "butter (50 g) ingredient_id=i1" in result
        assert "matched by name" in result and "uses: butter 50 g" in result

    @respx.mock
    async def test_annotating_sends_the_fingerprint_and_steps(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        written = {**self.RECIPE, "steps_source": "ai"}
        route = respx.put(f"{API}/recipes/r1/steps").mock(return_value=httpx.Response(200, json=written))
        steps = [{"text": "Melt half the butter.", "ingredients": [{"ingredient_id": "i1", "amount": "25 g"}]}]
        result = await server.annotate_recipe_steps("chilli", "abc123", steps)
        assert json.loads(route.calls.last.request.content) == {"fingerprint": "abc123", "steps": steps}
        assert "written by an assistant" in result

    @respx.mock
    async def test_a_stale_fingerprint_is_explained(self):
        respx.get(f"{API}/recipes").mock(return_value=httpx.Response(200, json=[_library_recipe("r1", "Chilli")]))
        respx.put(f"{API}/recipes/r1/steps").mock(
            return_value=httpx.Response(409, json={"detail": "'Chilli' has changed since you read it"})
        )
        result = await server.annotate_recipe_steps("chilli", "old", [{"text": "x"}])
        assert "changed since you read it" in result
