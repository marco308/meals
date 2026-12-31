"""Names into records (#320): a tool acts on the one thing a name means, or
says what else it could have meant and writes nothing."""

import json

import httpx
import pytest
import respx

from meals_mcp import server

API = "http://testserver"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("MEALS_API_URL", API)
    monkeypatch.setenv("MEALS_API_TOKEN", "meals_test-token")


@pytest.fixture
def api():
    with respx.mock(assert_all_called=False) as router:
        yield router


def _serve(api, path, body):
    api.get(f"{API}{path}").mock(return_value=httpx.Response(200, json=body))


def _writes(api) -> list[tuple[str, str]]:
    return [(c.request.method, c.request.url.path) for c in api.calls if c.request.method != "GET"]


def _meal(id, name, **extra):
    return {"id": id, "name": name, "slot": "dinner", "recipes": [], "loose_ingredients": [], **extra}


def _recipe(id, title, **extra):
    return {"id": id, "title": title, "servings": None, "times_cooked": 0, "last_cooked_at": None, **extra}


def _batch(id, label, portions=1):
    return {"id": id, "label": label, "portions": portions, "frozen_on": "2026-08-01", "note": None}


def _line(id, name, display="", **extra):
    return {"id": id, "name": name, "display": display, "aisle": "🥫", "aisle_label": "Tins & jars", **extra}


CURRIES = [_meal("m1", "Chicken curry"), _meal("m2", "Lentil curry")]
TWINS = [_meal("m1", "Chilli", loose_ingredients=[{"name": "rice"}]), _meal("m2", "Chilli", times_cooked=3)]
RECIPES = [_recipe("r1", "Chicken curry"), _recipe("r2", "Lentil curry")]


class TestMeals:
    async def test_an_ambiguous_delete_lists_the_candidates_and_deletes_nothing(self, api):
        _serve(api, "/meals", CURRIES)
        result = await server.delete_meal("curry")
        assert "Chicken curry" in result and "Lentil curry" in result
        assert "[id: m2]" in result and "Nothing was changed" in result
        assert _writes(api) == []

    @pytest.mark.parametrize("blank", ["", "   "])
    async def test_a_blank_name_is_refused(self, api, blank):
        _serve(api, "/meals", CURRIES[:1])
        assert "blank" in await server.delete_meal(blank)
        assert "blank" in await server.update_meal(blank, new_name="x")
        assert _writes(api) == []

    async def test_an_exact_name_beats_a_longer_one(self, api):
        _serve(api, "/meals", [_meal("m1", "Chicken curry"), _meal("m2", "Curry")])
        api.delete(f"{API}/meals/m2").mock(return_value=httpx.Response(204))
        assert "Deleted 'Curry'" in await server.delete_meal(" CURRY ")

    async def test_two_meals_of_one_name_are_told_apart_by_id(self, api):
        _serve(api, "/meals", TWINS)
        api.delete(f"{API}/meals/m2").mock(return_value=httpx.Response(204))
        refusal = await server.delete_meal("chilli")
        assert "the id of the one you mean" in refusal
        assert "never cooked): rice [id: m1]" in refusal and "cooked 3×" in refusal, (
            "something has to say which is which"
        )
        assert _writes(api) == []
        assert "Deleted 'Chilli'" in await server.delete_meal("m2")


class TestRecipes:
    @pytest.mark.parametrize("name", ["curry", ""])
    async def test_every_tool_that_writes_refuses(self, api, name):
        _serve(api, "/recipes", RECIPES)
        for result in (
            await server.delete_recipe(name),
            await server.update_recipe(name, servings=4),
            await server.set_recipe_image(name, "https://x.com/a.jpg"),
            await server.reparse_recipe(name, force=True),
            await server.annotate_recipe_steps(name, "f", [{"text": "x"}]),
        ):
            assert "nothing was changed" in result.lower()
        assert _writes(api) == []

    async def test_an_id_from_the_refusal_is_accepted(self, api):
        _serve(api, "/recipes", RECIPES)
        api.delete(f"{API}/recipes/r2").mock(return_value=httpx.Response(204))
        assert "[id: r2]" in await server.delete_recipe("curry")
        assert "Deleted 'Lentil curry'" in await server.delete_recipe("r2")


class TestUpdateMeal:
    PIE = _meal(
        "m1",
        "Pie night",
        recipes=[{"id": "r1", "title": "Cottage pie", "scale": 1.0}, {"id": "r2", "title": "Apple pie", "scale": 2.0}],
        loose_ingredients=[{"name": "frozen peas", "quantity": 200, "unit": "g"}, {"name": "gravy"}],
        from_freezer=[
            {"freezer_item_id": "f1", "label": "Chicken stock", "portions": 1},
            {"freezer_item_id": "f2", "label": "Chicken curry", "portions": 1},
        ],
    )

    def _mock(self, api):
        _serve(api, "/meals", [self.PIE])
        _serve(
            api,
            "/recipes",
            [_recipe("r1", "Cottage pie"), _recipe("r2", "Apple pie"), _recipe("r3", "Cottage loaf")],
        )
        return api.patch(f"{API}/meals/m1").mock(return_value=httpx.Response(200, json=self.PIE))

    async def test_part_of_a_title_scales_the_recipe_it_finds(self, api):
        """It used to find the pie, drop the scale, send 1.0 and say it was done."""
        route = self._mock(api)
        await server.update_meal("pie night", scale_recipes={"cottage": 2})
        assert json.loads(route.calls.last.request.content)["recipes"] == [
            {"recipe_id": "r1", "scale": 2},
            {"recipe_id": "r2", "scale": 2.0},
        ]
        await server.update_meal("pie night", recipe_servings={"cottage": 6})
        assert json.loads(route.calls.last.request.content)["recipes"][0] == {"recipe_id": "r1", "servings": 6}

    async def test_a_recipe_added_in_the_same_call_can_be_scaled(self, api):
        route = self._mock(api)
        await server.update_meal("pie night", add_recipes=["loaf"], scale_recipes={"loaf": 3})
        assert {"recipe_id": "r3", "scale": 3} in json.loads(route.calls.last.request.content)["recipes"]

    @pytest.mark.parametrize(
        ("change", "says"),
        [
            ({"scale_recipes": {"pie": 2}}, "Apple pie"),
            ({"scale_recipes": {"loaf": 2}}, "add_recipes"),
            ({"scale_recipes": {"": 2}}, "blank"),
            ({"scale_recipes": {"cottage": 2, "Cottage pie": 3}}, "one number"),
            ({"remove_recipes": ["pie"]}, "Cottage pie"),
            ({"remove_recipes": ["Cottage loaf"]}, "isn't in 'Pie night'"),
            ({"add_recipes": ["cottage"]}, "Cottage loaf"),
            ({"remove_loose_ingredients": ["carrots"]}, "frozen peas"),
            ({"remove_loose_ingredients": [" "]}, "blank"),
            ({"remove_from_freezer": ["chicken"]}, "Chicken stock"),
            ({"remove_from_freezer": ["lasagne"]}, "Chicken curry"),
        ],
    )
    async def test_a_name_that_settles_nothing_stops_the_whole_update(self, api, change, says):
        self._mock(api)
        result = await server.update_meal("pie night", new_name="Renamed", **change)
        assert says in result
        assert _writes(api) == []

    async def test_part_of_a_side_or_a_batch_takes_that_one_out(self, api):
        route = self._mock(api)
        await server.update_meal("pie night", remove_loose_ingredients=["peas"], remove_from_freezer=["f2"])
        body = json.loads(route.calls.last.request.content)
        assert [line["name"] for line in body["loose_ingredients"]] == ["gravy"]
        assert body["from_freezer"] == [{"freezer_item_id": "f1", "portions": 1}]


class TestCreateMeal:
    async def test_a_scale_for_no_recipe_in_the_meal_is_refused(self, api):
        result = await server.create_meal("Pie night", recipe_ids=["r1"], recipe_scales={"Cottage pie": 2})
        assert "'Cottage pie'" in result and "Nothing was created" in result
        assert _writes(api) == []

    async def test_a_blank_freezer_name_is_refused(self, api):
        _serve(api, "/freezer", {"items": [_batch("f1", "Chilli")], "total_portions": 1})
        assert "blank" in await server.create_meal("Chilli night", from_freezer={"": 1})
        assert _writes(api) == []


class TestTheFreezer:
    STOCK = {
        "items": [_batch("f1", "Chicken stock"), _batch("f2", "Chicken curry", 2), _batch("f3", "chicken curry", 3)],
        "total_portions": 6,
    }

    @pytest.mark.parametrize("how", [{"all_of_it": True}, {"portions": 1}])
    async def test_two_foods_are_never_taken_as_one(self, api, how):
        _serve(api, "/freezer", self.STOCK)
        result = await server.take_from_freezer("chicken", **how)
        assert "Chicken stock" in result and "Chicken curry" in result
        assert _writes(api) == []

    async def test_every_batch_of_one_food_still_goes_together(self, api):
        _serve(api, "/freezer", self.STOCK)
        api.delete(url__startswith=f"{API}/freezer/").mock(return_value=httpx.Response(204))
        assert "5 portions gone" in await server.take_from_freezer("curry", all_of_it=True)
        assert _writes(api) == [("DELETE", "/freezer/f2"), ("DELETE", "/freezer/f3")]

    async def test_a_batch_id_means_that_batch_alone(self, api):
        _serve(api, "/freezer", self.STOCK)
        api.delete(f"{API}/freezer/f3").mock(return_value=httpx.Response(204))
        assert "3 portions gone" in await server.take_from_freezer("f3", all_of_it=True)
        assert _writes(api) == [("DELETE", "/freezer/f3")]

    async def test_a_batch_of_one_of_two_same_named_meals_asks_which(self, api):
        _serve(api, "/meals", TWINS)
        _serve(api, "/recipes", [])
        posted = api.post(f"{API}/freezer").mock(return_value=httpx.Response(201, json=_batch("f1", "Chilli")))
        refusal = await server.add_to_freezer("chilli")
        assert "[id: m1]" in refusal and "as_text=True" in refusal
        assert _writes(api) == []
        await server.add_to_freezer("m2")
        assert json.loads(posted.calls.last.request.content) == {"portions": 1, "meal_id": "m2"}

    async def test_free_text_because_several_fit_says_so(self, api):
        _serve(api, "/meals", CURRIES)
        _serve(api, "/recipes", [])
        api.post(f"{API}/freezer").mock(return_value=httpx.Response(201, json=_batch("f1", "curry")))
        result = await server.add_to_freezer("curry")
        assert "fits more than one" in result and "Lentil curry" in result


class TestThePlan:
    PLAN = {
        "id": "p1",
        "label": "This week",
        "meals": [
            {"id": "pm1", "cooked_at": None, "meal": _meal("m1", "Chilli")},
            {"id": "pm2", "cooked_at": "2026-08-17T18:00:00Z", "meal": _meal("m2", "Chilli")},
            {"id": "pm3", "cooked_at": None, "meal": _meal("m3", "Beef burgers")},
        ],
    }

    @pytest.mark.parametrize("name", ["chilli", "", "burgers"])
    async def test_no_plan_tool_guesses(self, api, name):
        _serve(api, "/plans/current", self.PLAN)
        for tool in (server.remove_meal_from_plan, server.mark_meal_cooked, server.undo_meal_cooked):
            await tool(name)
        assert _writes(api) == []

    async def test_the_id_in_the_refusal_picks_the_entry(self, api):
        _serve(api, "/plans/current", self.PLAN)
        api.delete(f"{API}/plans/p1/meals/pm2/cooked").mock(return_value=httpx.Response(200, json=self.PLAN))
        refusal = await server.undo_meal_cooked("chilli")
        assert "marked cooked) [id: m2]" in refusal
        await server.undo_meal_cooked("m2")
        assert _writes(api) == [("DELETE", "/plans/p1/meals/pm2/cooked")]


class TestTheShoppingList:
    def _mock(self, api, *items):
        _serve(api, "/shopping-list", {"items": list(items), "hidden_staples": 0})

    async def test_a_blank_name_never_ticks_the_only_line(self, api):
        self._mock(api, _line("i1", "milk", is_staple=True))
        for tool in (server.check_off, server.mark_already_have, server.need_staple):
            assert "blank" in await tool(" ")
        assert _writes(api) == []

    async def test_two_lines_of_one_food_can_be_told_apart(self, api):
        """The refusal said "be more specific" and there was nothing more to say."""
        self._mock(api, _line("i1", "tomato", "400 g"), _line("i2", "tomato", "×2"))
        api.patch(f"{API}/shopping-list/items/i2").mock(return_value=httpx.Response(200, json={}))
        refusal = await server.check_off("tomato")
        assert "tomato (400 g) [id: i1]" in refusal and "tomato (×2) [id: i2]" in refusal
        assert _writes(api) == []
        assert "Checked off tomato" in await server.check_off("i2")

    async def test_part_of_two_names_lists_only_those_two(self, api):
        self._mock(api, _line("i1", "olive oil"), _line("i2", "sesame oil"), _line("i3", "milk"))
        result = await server.check_off("oil")
        assert "olive oil" in result and "sesame oil" in result and "milk" not in result
        assert _writes(api) == []


class TestSupermarketsAndIngredients:
    async def test_a_blank_store_does_not_reset_the_order(self, api):
        _serve(api, "/supermarkets", [{"id": "s1", "name": "Aldi", "is_active": True}])
        assert "blank" in await server.switch_supermarket("")
        assert _writes(api) == []

    async def test_a_blank_ingredient_is_not_the_first_in_the_catalogue(self, api):
        _serve(api, "/ingredients", [{"id": "g1", "name": "anchovy"}])
        for result in (
            await server.delete_ingredient(" "),
            await server.set_ingredient_aisle("", "🥬"),
            await server.set_ingredient_value("", "budget"),
            await server.merge_ingredients("garlic", [""]),
            await server.merge_ingredients(" ", ["garlic"]),
        ):
            assert "blank" in result
        assert _writes(api) == []
