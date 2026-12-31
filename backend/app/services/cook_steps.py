"""Cook mode: a recipe's method as steps, each knowing its ingredients (Q29).

The method is stored as one text field, and stays that way: every client
written so far reads it, and the contract is additive-only. Steps are derived
from it on every read, so they can never disagree with it.

Which ingredients a step uses comes from one of two places:

- **matched**, here, by finding each ingredient's name in the step's text.
  Free, deterministic, and on every server, which is why it is the baseline.
  It cannot split an amount ("half the butter"), so it puts a line's whole
  amount on the first step that mentions it and none on the later ones.
- **ai**, written by the household's own assistant through
  `PUT /recipes/{id}/steps`. The backend never calls an LLM: the assistant
  reads the recipe and sends back steps with per-step amounts. They are stored
  against the recipe's `fingerprint`, and an edit to the method or the
  ingredients makes them stale, so the recipe falls back to matched rather
  than showing notes about a recipe that no longer exists.

`spoken` is the step as it should be read aloud: "200g" is "200 grams" to a
listener, and a speech engine left to it says "two hundred gee".
"""

import hashlib
import re
import unicodedata
import uuid
from dataclasses import dataclass, field

from app.services.wordforms import singular_word

# ------------------------------------------------------------------ splitting

# "1.", "1)", "Step 1:", "Step 1 -": a step's own number, which the client
# draws for itself.
_STEP_NUMBER = re.compile(r"^\s*(?:step\s*)?\d{1,3}\s*[.):\-–]\s*", re.IGNORECASE)
_BARE_STEP = re.compile(r"^\s*step\s*\d{1,3}\s*$", re.IGNORECASE)
# "For the sauce:" heads the steps below it rather than being one.
_MAX_SECTION_CHARS = 60
# How much of a method is read for steps. Steps are derived on every read of
# a recipe, on the event loop, so what that costs has to be bounded by
# something other than what was stored: the field itself has no limit, and
# gaining one now would refuse an edit to a recipe an older client already
# holds. A long method is a few thousand characters; past this the rest is
# still in `instructions`, and simply has no steps.
MAX_METHOD_CHARS = 50_000


@dataclass
class Step:
    text: str
    section: str | None = None


def split_steps(instructions: str | None) -> list[Step]:
    """The method, one step per line, with numbering stripped and short
    lines ending in a colon taken as section headings for the steps below."""
    if not instructions:
        return []
    steps: list[Step] = []
    section: str | None = None
    for raw in instructions[:MAX_METHOD_CHARS].splitlines():
        text = step_text(raw.strip())
        if not text:
            continue
        if is_section(text):
            section = text[:-1].strip() or None
            continue
        steps.append(Step(text=text, section=section))
    return steps


def step_text(line: str) -> str:
    """A line of the method without its number; "" when that was all of it.
    What is left is always the end of the line."""
    return "" if _BARE_STEP.match(line) else _STEP_NUMBER.sub("", line, count=1).strip()


def is_section(text: str) -> bool:
    return text.endswith(":") and len(text) <= _MAX_SECTION_CHARS


# ------------------------------------------------------------------ fingerprint


def fingerprint(instructions: str | None, ingredient_ids: list[uuid.UUID]) -> str:
    """What an assistant's step notes were written against: the method's
    text and the set of foods. Changing either makes the notes stale."""
    digest = hashlib.sha256()
    digest.update((instructions or "").strip().encode())
    for ingredient_id in sorted({str(i) for i in ingredient_ids}):
        digest.update(b"\0" + ingredient_id.encode())
    return digest.hexdigest()[:16]


# ------------------------------------------------------------------ matching

# Words in an ingredient's name that say which one rather than what it is,
# so they never stand for the food alone: "red" is not an onion.
_DESCRIPTORS = frozenset(
    """
    a an and of the for to in with or
    fresh dried dry ground large small medium big little whole half
    red green yellow white black brown pink golden orange purple
    chopped sliced diced minced grated crushed shredded peeled finely roughly thinly
    unsalted salted light dark extra virgin plain self raising free range
    boneless skinless smoked unsmoked frozen tinned canned jarred baby ripe
    hot mild sweet sea flaked flat cooked raw fat low full skimmed semi
    caster granulated icing soft firm strong thick thin double single
    leftover good quality organic british
    """.split()  # noqa: SIM905 - a word list reads better as words
)

# Last words that make a name a product of its first: chicken stock is made
# from chicken but is not "the chicken" a step means.
PRODUCTS = frozenset(
    """
    stock broth gravy sauce paste puree ketchup powder flakes granules cube
    oil vinegar juice zest extract essence milk cream water seeds
    """.split()  # noqa: SIM905 - a word list reads better as words
)

# Last words that say which part or shape of a food this is. The word before
# them is the food, so it names it too: "chicken" is the chicken thigh.
_CUTS = frozenset(
    """
    breast thigh leg wing drumstick fillet chop steak shoulder loin tenderloin belly
    rib shank neck cheek butt chuck brisket joint cutlet mince meat cheese
    """.split()  # noqa: SIM905 - a word list reads better as words
)
# And these say nothing without it: "cut into strips" is not the bacon strips.
_SHAPES = frozenset(
    """
    piece strip cube slice chunk wedge half ring stick rasher floret clove leaf
    sprig stalk seed flake granule ball roast
    """.split()  # noqa: SIM905 - a word list reads better as words
)
# What a method makes for itself, so alone it is that and not the bottle:
# "simmer the sauce" is not the fish sauce, nor "to a paste" the tomato paste.
_MADE_HERE = frozenset(["sauce", "paste", "powder", "gravy", "dressing", "marinade", "mix"])
# Where a name stops naming: "oil for frying", "salsa from a jar".
_ASIDES = frozenset(["for", "from", "with", "on", "to", "in"])
# How many words of a longer name are enough to be sure of it.
_MAX_RUN = 3

_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")
# "purée" and "puree" are one word, and so are "goat’s" and "goat's". Letter
# for letter, so a word's place in the folded text is its place in the text.
_FOLD = {ord("’"): "'"} | {
    code: unicodedata.normalize("NFD", chr(code))[0] for code in range(0xC0, 0x250) if chr(code).isalpha()
}


@dataclass(frozen=True)
class Line:
    ingredient_id: uuid.UUID
    name: str
    display: str  # the line's amount for cooking, "" when it has none


@dataclass
class StepIngredient:
    ingredient_id: uuid.UUID
    name: str
    amount: str | None


@dataclass
class CookStep:
    text: str
    section: str | None
    spoken: str
    ingredients: list[StepIngredient] = field(default_factory=list)


@dataclass(frozen=True)
class Mention:
    """A food named in a text, as a run of its words."""

    start: int
    end: int  # exclusive
    ingredient_id: uuid.UUID


def _words(text: str) -> list[str]:
    return [word for word, _, _ in word_spans(text)]


def word_spans(text: str) -> list[tuple[str, int, int]]:
    """Each word, singular, and where it sits in `text.lower()`."""
    folded = text.lower().translate(_FOLD)
    return [(singular_word(match[0]), match.start(), match.end()) for match in _WORD.finditer(folded)]


def _only_describes(word: str) -> bool:
    """A word that says which or how, never what: "red", "roasted"."""
    return word in _DESCRIPTORS or len(word) <= 2 or (word.endswith("ed") and not word.endswith("eed"))


def _naming_part(words: tuple[str, ...]) -> tuple[str, ...]:
    """A name without what trails after it: "flour tortilla seeded or plain"
    is a flour tortilla, but "bone in pork chop" is a pork chop."""
    for at, word in enumerate(words):
        said_what = not all(map(_only_describes, words[:at]))
        if word in _ASIDES and said_what and words[at - 1] not in ("bone", "skin", "shell"):
            words = words[:at]
            break
    end = len(words)
    while end and _only_describes(words[end - 1]):
        end -= 1
    return words[:end] or words


def _words_alone(name: tuple[str, ...]) -> set[str]:
    """The words of a name that can stand for the food by themselves: the one
    it ends on, which is what the food is, and never one that only says which.
    A burger sauce is not "the burger", nor baking soda "the baking". Where a
    name ends on a cut or a shape, the food is the word before that."""
    words = _naming_part(name)
    alone: set[str] = set()
    if "and" in words:
        # "salt and black pepper" is two foods; "cinnamon and raisin bagel" is one.
        at = words.index("and")
        if at and sum(not _only_describes(word) for word in words[at + 1 :]) == 1:
            alone.add(words[at - 1])
    end = len(words)
    while end and (words[end - 1] in _CUTS or words[end - 1] in _SHAPES):
        end -= 1
    if not end or _only_describes(words[end - 1]):
        alone.update(words[-1:])  # "ground cloves"
    else:
        alone.update(word for word in words[end:] if word in _CUTS)
        # Not the cream of "cream cheese", nor the stock of a "stock cube".
        if end == len(words) or words[end - 1] not in PRODUCTS:
            alone.add(words[end - 1])
    return {word for word in alone if not _only_describes(word) and word not in _MADE_HERE}


def food_aliases(lines: list[Line]) -> dict[tuple[str, ...], uuid.UUID]:
    """Each food's full name, and every shorter way to say it that means that
    food and no other in this recipe. That is a run of its words ("curry
    powder" for roasted curry powder), one of them with its last ("pickled
    onion" for pickled red onion), or the one word that says what it is:
    "olive oil" is also "oil" unless there is a second oil, and "red onion"
    is "onion" but never "red". A word shared with something made from it
    still names the food itself: "chicken" is the chicken thigh, not the
    chicken stock."""
    foods: dict[uuid.UUID, tuple[str, ...]] = {}
    for line in lines:
        foods.setdefault(line.ingredient_id, tuple(_words(line.name)))
    aliases: dict[tuple[str, ...], uuid.UUID] = {}
    owners: dict[str, set[uuid.UUID]] = {}
    runs: dict[tuple[str, ...], set[uuid.UUID]] = {}
    for ingredient_id, words in foods.items():
        if words:
            aliases[words] = ingredient_id
        for word in words:
            owners.setdefault(word, set()).add(ingredient_id)
        shorter = [words[at : at + size] for size in range(2, _MAX_RUN + 1) for at in range(len(words) - size + 1)]
        shorter += [(word, words[-1]) for word in words[:-2]]
        for run in shorter:
            if not _only_describes(run[-1]):
                runs.setdefault(run, set()).add(ingredient_id)
    for run, ids in runs.items():
        if len(ids) == 1:
            aliases.setdefault(run, next(iter(ids)))
    alone = {ingredient_id: _words_alone(words) for ingredient_id, words in foods.items()}
    for word, ids in owners.items():
        if len(ids) > 1:
            # Shared by several: it still means the one that isn't a product
            # made from it, when there is exactly one of those.
            ids = {i for i in ids if foods[i][-1] == word or foods[i][-1] not in PRODUCTS}
        if len(ids) == 1 and word in alone[next(iter(ids))]:
            aliases.setdefault((word,), next(iter(ids)))
    return aliases


def find_mentions(words: list[str], aliases: dict[tuple[str, ...], uuid.UUID]) -> list[Mention]:
    """Every naming of a food, in order. Longer names claim their words
    first, so "chicken stock" is never also the chicken."""
    # Looked up by first word, so a step costs its own length rather than its
    # length times every name in the recipe.
    by_first_word: dict[str, list[tuple[int, tuple[str, ...]]]] = {}
    for rank, alias in enumerate(aliases):
        by_first_word.setdefault(alias[0], []).append((rank, alias))
    candidates: list[tuple[int, int, int, tuple[str, ...]]] = []
    for start, word in enumerate(words):
        for rank, alias in by_first_word.get(word, ()):
            if tuple(words[start : start + len(alias)]) == alias:
                candidates.append((-len(alias), rank, start, alias))
    found: list[Mention] = []
    claimed = [False] * len(words)
    for _, _, start, alias in sorted(candidates):
        size = len(alias)
        if any(claimed[start : start + size]):
            continue
        claimed[start : start + size] = [True] * size
        found.append(Mention(start, start + size, aliases[alias]))
    return sorted(found, key=lambda mention: mention.start)


def _foods_named(words: list[str], aliases: dict[tuple[str, ...], uuid.UUID]) -> list[uuid.UUID]:
    """The foods a step names, once each, in the order it names them."""
    return list(dict.fromkeys(mention.ingredient_id for mention in find_mentions(words, aliases)))


def _amounts(lines: list[Line]) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    """Each food's name and amount. A food on two lines ("butter, plus extra
    for greasing") is one food with both amounts."""
    names: dict[uuid.UUID, str] = {}
    amounts: dict[uuid.UUID, list[str]] = {}
    for line in lines:
        names.setdefault(line.ingredient_id, line.name)
        if line.display:
            amounts.setdefault(line.ingredient_id, []).append(line.display)
    return names, {key: " + ".join(value) for key, value in amounts.items()}


def matched_steps(instructions: str | None, lines: list[Line]) -> list[CookStep]:
    """Steps with the ingredients found in their text. A food's amount goes
    on the first step that names it: later mentions are usually the same
    food coming back ("return the chicken"), not more of it."""
    aliases = food_aliases(lines)
    names, amounts = _amounts(lines)
    seen: set[uuid.UUID] = set()
    steps: list[CookStep] = []
    for step in split_steps(instructions):
        ingredients = []
        for ingredient_id in _foods_named(_words(step.text), aliases):
            amount = amounts.get(ingredient_id) if ingredient_id not in seen else None
            seen.add(ingredient_id)
            ingredients.append(StepIngredient(ingredient_id, names[ingredient_id], amount))
        steps.append(CookStep(step.text, step.section, spoken_text(step.text), ingredients))
    return steps


def stored_steps(stored: list[dict], lines: list[Line]) -> list[CookStep]:
    """An assistant's steps as stored. A food it named that is no longer in
    the recipe is dropped; the fingerprint already makes that rare."""
    names, amounts = _amounts(lines)
    steps: list[CookStep] = []
    for step in stored:
        ingredients = []
        for entry in step.get("ingredients", []):
            try:
                ingredient_id = uuid.UUID(str(entry.get("ingredient_id")))
            except ValueError:
                continue
            if ingredient_id in names:
                ingredients.append(StepIngredient(ingredient_id, names[ingredient_id], entry.get("amount")))
        text = str(step.get("text", ""))
        steps.append(CookStep(text, step.get("section"), spoken_text(text), ingredients))
    return steps


# ------------------------------------------------------------------ speaking

_UNIT_WORDS: dict[str, tuple[str, str]] = {
    "g": ("gram", "grams"),
    "gr": ("gram", "grams"),
    "kg": ("kilogram", "kilograms"),
    "mg": ("milligram", "milligrams"),
    "ml": ("millilitre", "millilitres"),
    "l": ("litre", "litres"),
    "cl": ("centilitre", "centilitres"),
    "tsp": ("teaspoon", "teaspoons"),
    "tbsp": ("tablespoon", "tablespoons"),
    "tbs": ("tablespoon", "tablespoons"),
    "cm": ("centimetre", "centimetres"),
    "mm": ("millimetre", "millimetres"),
    "oz": ("ounce", "ounces"),
    "lb": ("pound", "pounds"),
    "lbs": ("pound", "pounds"),
    "min": ("minute", "minutes"),
    "mins": ("minute", "minutes"),
    "hr": ("hour", "hours"),
    "hrs": ("hour", "hours"),
    "sec": ("second", "seconds"),
    "secs": ("second", "seconds"),
}

_VULGAR = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8"}
# A fraction on its own, after a whole number, and before a unit:
# "half the butter", "1 and a half", "half a teaspoon".
_FRACTION_WORDS: dict[str, tuple[str, str, str]] = {
    "1/2": ("half", "a half", "half a"),
    "1/4": ("a quarter", "a quarter", "a quarter of a"),
    "3/4": ("three quarters", "three quarters", "three quarters of a"),
    "1/3": ("a third", "a third", "a third of a"),
    "2/3": ("two thirds", "two thirds", "two thirds of a"),
    "1/8": ("an eighth", "an eighth", "an eighth of a"),
}

_NUMBER = r"\d+(?:[.,]\d+)?"
_FRACTIONS = "|".join(re.escape(f) for f in _FRACTION_WORDS)
_UNITS = "|".join(sorted(_UNIT_WORDS, key=len, reverse=True))
# A unit abbreviation's own full stop goes with it, but not a sentence's.
_UNIT = rf"({_UNITS})\b(?:\.(?=\s+(?-i:[a-z])))?"
_MIXED_AMOUNT = re.compile(rf"\b(\d+)\s+({_FRACTIONS})\s*{_UNIT}", re.IGNORECASE)
_FRACTION_AMOUNT = re.compile(rf"(?<![\d/])({_FRACTIONS})\s*{_UNIT}", re.IGNORECASE)
_AMOUNT = re.compile(rf"\b({_NUMBER})\s*{_UNIT}", re.IGNORECASE)
_MIXED = re.compile(rf"\b(\d+)\s+({_FRACTIONS})(?![\d/])")
_FRACTION = re.compile(rf"(?<![\d/])({_FRACTIONS})(?![\d/])")
_RANGE = re.compile(rf"\b({_NUMBER})\s*[-–]\s*({_NUMBER})\b")
# One run of spaces either side of an optional sign, never two runs side by
# side: `\s*°?\s*` shares a run of spaces out every possible way before giving
# up, which is quadratic in the run (and ran on every read of the recipe).
_DEGREES = re.compile(rf"\b({_NUMBER})\s*(?:°\s*)?([CF])\b(?!\w)")
_DEGREE_SIGN = re.compile(rf"\b({_NUMBER})\s*°")
_TIMES = re.compile(rf"\b({_NUMBER})\s*x\s*(?=\d)", re.IGNORECASE)
# "200C/180C fan/gas 6" is three ways to set one oven.
_ALTERNATIVES = re.compile(r"(?<=\w)\s*/\s*(?=\w)")
_ABBREVIATIONS = (
    (re.compile(r"\bapprox\.?(?=\s|$)", re.IGNORECASE), "approximately"),
    (re.compile(r"\btemp\.?(?=\s|$)", re.IGNORECASE), "temperature"),
    (re.compile(r"\s&\s"), " and "),
)


def _unit(unit: str, number: str) -> str:
    singular, plural = _UNIT_WORDS[unit.lower()]
    return singular if number == "1" else plural


def spoken_text(text: str) -> str:
    """The step as it should sound: units, temperatures, ranges and
    fractions in words, and abbreviations expanded. Whole numbers are left
    as digits, which every speech engine reads well."""
    for glyph, ascii_fraction in _VULGAR.items():
        text = re.sub(rf"(\d){glyph}", rf"\1 {ascii_fraction}", text)
        text = text.replace(glyph, ascii_fraction)
    text = text.replace("⁄", "/")
    text = _DEGREES.sub(lambda m: f"{m[1]} degrees{' Fahrenheit' if m[2] == 'F' else ''}", text)
    text = _DEGREE_SIGN.sub(lambda m: f"{m[1]} degrees", text)
    text = _TIMES.sub(lambda m: f"{m[1]} times ", text)
    text = _RANGE.sub(lambda m: f"{m[1]} to {m[2]}", text)
    # After the range, so "5 to 10 mins" is ten minutes.
    text = _MIXED_AMOUNT.sub(lambda m: f"{m[1]} and {_FRACTION_WORDS[m[2]][1]} {_unit(m[3], '2')}", text)
    text = _FRACTION_AMOUNT.sub(lambda m: f"{_FRACTION_WORDS[m[1]][2]} {_unit(m[2], '1')}", text)
    text = _AMOUNT.sub(lambda m: f"{m[1]} {_unit(m[2], m[1])}", text)
    text = _MIXED.sub(lambda m: f"{m[1]} and {_FRACTION_WORDS[m[2]][1]}", text)
    text = _FRACTION.sub(lambda m: _FRACTION_WORDS[m[1]][0], text)
    text = _ALTERNATIVES.sub(", or ", text)
    for pattern, replacement in _ABBREVIATIONS:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s{2,}", " ", text).strip()
