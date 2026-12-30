"""Amounts beside the foods in a recipe's method (services/method_amounts.py, Q34)."""

import time
import uuid

import pytest

from app.services.cook_steps import MAX_METHOD_CHARS, Line, stored_steps
from app.services.method_amounts import method_lines


def _foods(**amounts: str) -> list[Line]:
    return [Line(uuid.uuid4(), name.replace("_", " "), amount) for name, amount in amounts.items()]


def _show(method: str | None, lines: list[Line], steps=None) -> str:
    shown = method_lines(method, lines, steps)
    return "\n".join("".join(p.text + (f" ({p.amount})" if p.amount else "") for p in line) for line in shown)


def test_the_recipe_that_asked_for_it():
    lines = _foods(
        thick_bone_in_pork_chop="×1",
        salt="",
        black_pepper="",
        vegetable_oil="1 tbsp",
        cider="100 ml",
        wholegrain_mustard="1 tsp",
        unsalted_butter="10 g",
    )
    method = """Heat the water bath to 60°C.
Lower in the vacuum-sealed pork chop, fully under the water. Cook for 1 hour 30 minutes, or 2 hours if it is thicker.
Take the chop out of the bag and pat it very dry with kitchen paper. Season with salt and black pepper.
Get a heavy pan very hot with the vegetable oil. Hold the chop on its fat edge for 1 to 2 minutes until crisp.
Turn the heat to medium. Pour in the cider and scrape up the brown bits, then bubble for 2 to 3 minutes.
Take the pan off the heat and stir in the wholegrain mustard and butter. Taste, adjust the salt and serve."""
    assert _show(method, lines) == (
        method.replace("vegetable oil", "vegetable oil (1 tbsp)")
        .replace("cider", "cider (100 ml)")
        .replace("wholegrain mustard", "wholegrain mustard (1 tsp)")
        .replace("butter", "butter (10 g)")
    )


@pytest.mark.parametrize(
    ("method", "shown"),
    [
        # First mention only.
        ("Melt the butter.\nPour the butter over.", "Melt the butter (50 g).\nPour the butter over."),
        # Said already.
        ("Melt 50g butter.", None),
        ("Melt the butter (50g).", None),
        ("Melt 50 g of the butter.", None),
        ("Melt a knob of butter.", None),
        # Used in parts, wherever the method says so.
        ("Melt half the butter.", None),
        ("Melt ½ the butter.", None),
        ("Melt a third of the butter.", None),
        ("Melt the butter.\nStir in the remaining butter.", None),
        ("Melt the butter.\nStir in the rest of the butter.", None),
        ("Melt the butter, reserving a tablespoon.", None),
        ("Stir in the remaining sugar and butter.", None),
        ("Melt the butter.\nAdd 1 tbsp butter to finish.", None),
        # Numbers and fractions about something else.
        ("After 5 minutes add the butter.", "After 5 minutes add the butter (50 g)."),
        ("Fry for 1 to 2 minutes the butter.", "Fry for 1 to 2 minutes the butter (50 g)."),
        ("Heat to 180C, melt butter.", "Heat to 180C, melt butter (50 g)."),
        ("Cut the loaf in half and butter it.", "Cut the loaf in half and butter (50 g) it."),
        ("Fry half the leeks and the butter.", "Fry half the leeks and the butter (50 g)."),
        # A verb, or another thing altogether.
        ("Butter the tin.\nMelt the butter.", "Butter the tin.\nMelt the butter (50 g)."),
        ("Add the butter a little at a time.", "Add the butter (50 g) a little at a time."),
        ("Chill the butter mixture.", None),
        ("Fry the butter-soaked bread.", None),
        # A heading is not a step.
        ("For the butter topping:\nMelt the butter.", "For the butter topping:\nMelt the butter (50 g)."),
        ("1. Melt the butter.\n2. Serve.", "1. Melt the butter (50 g).\n2. Serve."),
    ],
)
def test_one_food(method, shown):
    assert _show(method, _foods(butter="50 g")) == (shown or method)


def test_the_amount_never_lands_inside_a_name():
    assert _show("Fry the pork chops.", _foods(thick_pork_chop="×2")) == "Fry the pork chops (×2)."
    assert _show("Fry the chicken pieces.", _foods(chicken="500 g")) == "Fry the chicken pieces (500 g)."
    assert _show("Add the rosé.", _foods(rosé="100 ml")) == "Add the rosé (100 ml)."


def test_stock_is_not_the_chicken():
    assert _show("Add chicken stock.", _foods(chicken="500 g")) == "Add chicken stock."


@pytest.mark.parametrize(
    ("foods", "method", "shown"),
    [
        # All from real recipes.
        (
            {"burger_sauce": "some", "brioche_bun": "×4"},
            "Toast the burger buns.",
            "Toast the burger buns (×4).",
        ),
        (
            {"pickled_green_chilli": "×8", "red_onion": "×2"},
            "Scatter over the pickled onion.",
            "Scatter over the pickled onion (×2).",
        ),
        (
            {"fish_sauce": "3 tbsp", "garlic": "2 cloves"},
            "To make the garlic dipping sauce, pound the garlic. Add the fish sauce.",
            "To make the garlic dipping sauce, pound the garlic (2 cloves). Add the fish sauce (3 tbsp).",
        ),
        (
            {"crunchy_peanut_butter": "2 tbsp"},
            "To make the peanut dipping sauce, warm the peanut butter.",
            "To make the peanut dipping sauce, warm the peanut butter (2 tbsp).",
        ),
        (
            {"lemon": "zest of 1"},
            "Lemon finish: grate over the lemon.",
            "Lemon finish: grate over the lemon (zest of 1).",
        ),
        (
            {"lemon": "×2", "tahini": "50 g"},
            "Drizzle with the lemon tahini.",
            "Drizzle with the lemon tahini.",
        ),
        # A label is not an instruction that ends in a colon.
        ({"butter": "50 g"}, "Melt the butter: it should foam.", "Melt the butter (50 g): it should foam."),
        ({"butter": "50 g"}, "Stir. Butter finish: beat it in.", "Stir. Butter finish: beat it in."),
        # And what the shorter names are for.
        ({"olive_oil": "1 tbsp"}, "Heat the oil.", "Heat the oil (1 tbsp)."),
        ({"red_onion": "×2"}, "Fry the onion.", "Fry the onion (×2)."),
        ({"chicken_thigh": "500 g"}, "Brown the chicken.", "Brown the chicken (500 g)."),
        ({"roasted_curry_powder": "2 tbsp"}, "Add the curry powder.", "Add the curry powder (2 tbsp)."),
    ],
)
def test_a_shared_word_is_not_the_food(foods, method, shown):
    assert _show(method, _foods(**foods)) == shown


def test_an_accent_does_not_hide_a_word():
    lines = _foods(chopped_tomatoes="2 tins", tomato_puree="2 tbsp")
    assert _show("Stir in the tomato purée, then the tomatoes.", lines) == (
        "Stir in the tomato purée (2 tbsp), then the tomatoes (2 tins)."
    )
    assert _show("Stir in the tomato purée.", _foods(chopped_tomatoes="2 tins")) == "Stir in the tomato purée."


def test_one_of_something_is_not_worth_saying():
    assert _show("Add the bay leaf and onion.", _foods(bay_leaf="1 leaf", onion="×1")) == "Add the bay leaf and onion."


def test_a_food_on_two_lines_has_no_one_amount():
    butter = uuid.uuid4()
    assert _show("Melt the butter.", [Line(butter, "butter", "50 g"), Line(butter, "butter", "10 g")]) == (
        "Melt the butter."
    )


def test_no_method_is_no_lines():
    assert method_lines(None, _foods(butter="50 g")) == []
    assert method_lines("\n \n", _foods(butter="50 g")) == []


def test_text_whose_lower_case_is_longer_is_left_alone():
    assert _show("İİİ butter", _foods(butter="50 g")) == "İİİ butter"


class TestAssistantSteps:
    METHOD = "1. Fry the onion in half the butter. Season.\n2. Off the heat, beat in the butter."

    def _steps(self, lines, *steps):
        ids = {line.name: str(line.ingredient_id) for line in lines}
        return stored_steps(
            [
                {"text": text, "ingredients": [{"ingredient_id": ids[n], "amount": a} for n, a in amounts.items()]}
                for text, amounts in steps
            ],
            lines,
        )

    def test_a_split_amount_goes_on_each_step(self):
        lines = _foods(onion="×2", butter="50 g")
        steps = self._steps(
            lines,
            ("Fry the onion in half the butter.", {"onion": "×2", "butter": "25 g"}),
            ("Season.", {}),
            ("Off the heat, beat in the butter.", {"butter": "25 g"}),
        )
        assert _show(self.METHOD, lines, steps) == (
            "1. Fry the onion (×2) in half the butter (25 g). Season.\n2. Off the heat, beat in the butter (25 g)."
        )

    def test_an_amount_the_step_already_says_is_not_repeated(self):
        lines = _foods(butter="50 g")
        steps = self._steps(lines, ("Fry the onion in half the butter.", {"butter": "half"}))
        assert _show(self.METHOD, lines, steps) == self.METHOD

    def test_a_reworded_step_shows_only_what_is_used_all_at_once(self):
        lines = _foods(onion="×2", butter="50 g")
        steps = self._steps(
            lines,
            ("Soften the onions in butter.", {"onion": "× 2", "butter": "25 g"}),
            ("Finish with butter.", {"butter": "25 g"}),
        )
        assert _show(self.METHOD, lines, steps) == self.METHOD.replace("onion", "onion (×2)")


@pytest.mark.parametrize(
    "unit", ["butter ", "half ", "1 ", "( ", "butter (", "a ", "the remaining butter, ", "butter: ", "butter dipping "]
)
def test_a_hostile_method_is_linear(unit):
    lines = _foods(butter="50 g")
    method = unit * (MAX_METHOD_CHARS // len(unit))
    started = time.perf_counter()
    method_lines(method, lines)
    assert time.perf_counter() - started < 2.0


def test_a_method_past_the_limit_is_still_shown():
    method = "Stir.\n" * MAX_METHOD_CHARS + "Melt the butter."
    shown = method_lines(method, _foods(butter="50 g"))
    assert len(shown) == MAX_METHOD_CHARS + 1
    assert [(part.text, part.amount) for part in shown[-1]] == [("Melt the butter.", None)]
