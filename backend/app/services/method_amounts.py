"""The method with each food's amount beside its name (Q34).

"Pour in the cider" reads "Pour in the cider (100 ml)", so nobody has to look
away from the step to find out how much. The amounts are worked out on every
read and never written into the method: a quantity edited later would leave a
stale one behind.

A wrong amount is worse than none, so a food gets no bracket when the method
uses it in parts ("half the butter", "the remaining oil") or gives an amount
itself ("add 2 tbsp of the oil"), or when the recipe lists it on two lines.
The exception is a recipe whose steps the household's assistant wrote: those
carry an amount per step, which goes on that step's own words.
"""

import re
import uuid
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

from app.services.cook_steps import (
    MAX_METHOD_CHARS,
    PRODUCTS,
    CookStep,
    Line,
    Mention,
    find_mentions,
    food_aliases,
    is_section,
    step_text,
    word_spans,
)

# A food's name followed by one of these is something else: the onion
# mixture, the garlic press, chicken stock when only the chicken is listed.
_NOT_THE_FOOD = PRODUCTS | frozenset(
    [
        "mixture",
        "mix",
        "dressing",
        "marinade",
        "press",
        "cooker",
        "pan",
        "pot",
        "dish",
        "knife",
        "grater",
        "squeezer",
        "wash",
        "dough",
        "batter",
    ]
)
# And by one of these is still the food, so the amount waits until after it.
_STILL_THE_FOOD = frozenset(
    [
        "breast",
        "thigh",
        "leg",
        "wing",
        "fillet",
        "piece",
        "strip",
        "cube",
        "slice",
        "chunk",
        "clove",
        "leaf",
        "floret",
        "wedge",
        "half",
        "ring",
    ]
)

# How far either side of a name is read. A few words is all that is needed,
# and a fixed reach keeps the whole pass linear in the method.
_REACH = 60

_NUMBER = r"(?:\d+(?:[.,/]\d+)?|[½¼¾⅓⅔⅛]|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve)\b)"
# Numbers that measure something other than food.
_NOT_AN_AMOUNT = re.compile(
    rf"{_NUMBER}(?:\s?(?:-|–|to|or)\s?{_NUMBER})?[\s-]?"
    r"(?:(?:minute|min|hour|hr|second|sec|degree|inch|side|pan|bowl|layer|batch|time)(?:e?s)?\b|[°%]|(?:c|f|cm|mm)\b)"
)
# "a pinch of salt" has said how much, as surely as "2 g" would.
_AMOUNT = re.compile(
    rf"{_NUMBER}(?!\s(?:of\s)?(?:the|your)\b)"
    r"|\ba\s(?:good\s|small\s|large\s|generous\s)?"
    r"(?:pinch|dash|handful|knob|bunch|sprig|splash|drizzle|glug|spoonful|sprinkle|sprinkling|few|little|bit)\b"
)
# Where the words about one food stop being about the next.
_NEW_THOUGHT = re.compile(r"[.;:!?,()]|\b(?:and|then|with|plus|or|in|into|on|over|to|from|for|until)\b")

_PART = re.compile(
    r"\bhalf\b(?!-|\sfat\b|\s?[,.;)]|\s(?:and|then|lengthways|lengthwise|widthways|crossways)\b)"
    r"|\b(?:third|thirds|quarter|quarters|rest)\sof\b"
    r"|[½¼¾⅓⅔⅛]\s(?:of\s)?(?:the|your)\b|\b\d/\d\s(?:of\s)?(?:the|your)\b"
    r"|\b(?:remaining|remainder|some|most|more|another|reserved)\b"
)
# "the remaining butter, sugar and eggs" is a part of all three, but in "half
# the butter and the garlic" the second "the" starts afresh.
_PART_ENDS = re.compile(r"[.;:!?()]|\b(?:then|until|add|stir|in|into|to|with|over|on|for|from)\b")
_DETERMINER = re.compile(r"\b(?:the|a|an|your)\b")
_HELD_BACK = re.compile(r"[^.;!?]*?\b(?:reserving|saving|holding back|keeping (?:a|some|half|back))\b")
_BRACKETED = re.compile(r"\s?\(([^)]*)")
# "Butter the tin", "oil a baking tray", but not "the butter a little at a time".
_VERB_OBJECT = re.compile(r"\s(?:a|an|the|your)\s(?!little\b|bit\b)")
# "Lemon finish: grate over the zest" names the step, not the lemon. A few
# words with no "the" among them, or it would be an instruction.
_LABEL = re.compile(r"(?:^|[.!?]\s)\s?(?![^:]{0,40}\b(?:the|a|an|your)\b)[^.,;:!?()]{1,40}:(?=\s)")
_THE = re.compile(r"\b(?:the|your)\s$")


@dataclass
class Part:
    text: str
    amount: str | None = None


@dataclass
class _Named:
    """A food named in the method, and what the words around it say."""

    word: int  # its first word, counted through the whole method
    line: int
    at: int  # where in the line its amount would go
    ingredient_id: uuid.UUID
    before: str
    states_amount: bool
    is_part: bool


def method_lines(
    instructions: str | None, lines: list[Line], assistant_steps: list[CookStep] | None = None
) -> list[list[Part]]:
    """The method's lines, each cut after the foods that show an amount."""
    # Nothing past MAX_METHOD_CHARS is read for foods, but it is still shown.
    texts: list[str] = []
    readable: set[int] = set()
    read = 0
    for raw in (instructions or "").splitlines():
        read += len(raw) + 1
        if text := raw.strip():
            if read <= MAX_METHOD_CHARS:
                readable.add(len(texts))
            texts.append(text)

    named, words = _read(texts, readable, lines)
    if assistant_steps is None:
        placed = _whole_amounts(named, _listed_once(lines))
    else:
        placed = _step_amounts(named, words, _listed_once(lines), assistant_steps)

    cuts: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for food, amount in placed:
        if not _just_one(amount, texts[food.line][: food.at]):
            cuts[food.line].append((food.at, amount))
    return [_cut(text, sorted(cuts[index])) for index, text in enumerate(texts)]


def _just_one(amount: str, text: str) -> bool:
    """One of something: "the pork chop (×1)" and "the bay leaf (1 leaf)" say
    nothing the sentence doesn't."""
    return amount == "×1" or (amount.startswith("1 ") and text.lower().endswith(amount[1:]))


def _cut(text: str, amounts: list[tuple[int, str]]) -> list[Part]:
    parts: list[Part] = []
    start = 0
    for at, amount in amounts:
        parts.append(Part(text[start:at], amount))
        start = at
    if start < len(text):
        parts.append(Part(text[start:]))
    return parts


def _listed_once(lines: list[Line]) -> dict[uuid.UUID, str]:
    """Foods with one amount. Two lines of butter are for two different jobs,
    and the method doesn't say which is which."""
    amounts: dict[uuid.UUID, list[str]] = defaultdict(list)
    for line in lines:
        amounts[line.ingredient_id].append(line.display)
    return {food: found[0] for food, found in amounts.items() if len(found) == 1 and found[0]}


# -------------------------------------------------------------------- reading


def _read(texts: list[str], readable: set[int], lines: list[Line]) -> tuple[list[_Named], list[str]]:
    """Every food the method names, and all its words. Headings are neither."""
    aliases = food_aliases(lines)
    names: dict[uuid.UUID, set[str]] = defaultdict(set)
    for alias, food in aliases.items():
        names[food].update(alias)
    named: list[_Named] = []
    words: list[str] = []
    for index, line in enumerate(texts):
        text = step_text(line)
        # Lowercasing a few letters changes their length, and then a position
        # in the one is not a position in the other.
        if index not in readable or not text or is_section(text) or len(text.lower()) != len(text):
            continue
        spans = word_spans(text)
        lowered = text.lower()
        offset = len(line) - len(text)
        labels = [match.span() for match in _LABEL.finditer(lowered)][::-1]
        mentions = find_mentions([word for word, _, _ in spans], aliases)
        compounds = _compounds(mentions, spans, lowered)
        previous_end = 0
        for mention in mentions:
            if spans[mention.start][1] < previous_end:
                continue  # "pork chop" named by both its words
            end_word = _whole_name(spans, mention, names[mention.ingredient_id], lowered)
            start, end = spans[mention.start][1], spans[end_word - 1][2]
            while labels and labels[-1][1] <= start:
                labels.pop()
            is_label = bool(labels) and labels[-1][0] <= start
            if (
                not is_label
                and mention not in compounds
                and not _is_something_else(spans, end_word, lowered, start, end)
            ):
                before = lowered[max(previous_end, start - _REACH) : start]
                named.append(
                    _Named(
                        word=len(words) + mention.start,
                        line=index,
                        at=offset + end,
                        ingredient_id=mention.ingredient_id,
                        before=before,
                        states_amount=_states_amount(before, lowered[end : end + _REACH]),
                        is_part=_is_part(lowered[max(0, start - _REACH) : start], lowered[end : end + _REACH]),
                    )
                )
            previous_end = end
        words.extend(word for word, _, _ in spans)
    return named, words


def _compounds(mentions: list[Mention], spans: list[tuple[str, int, int]], text: str) -> set[Mention]:
    """Foods named side by side are one thing made of both: garlic butter,
    lemon tahini. Neither one's amount is the amount of that."""
    found: set[Mention] = set()
    for one, other in pairwise(mentions):
        if one.ingredient_id != other.ingredient_id and text[spans[one.end - 1][2] : spans[other.start][1]] == " ":
            found |= {one, other}
    return found


def _whole_name(spans: list[tuple[str, int, int]], mention: Mention, names: set[str], text: str) -> int:
    """Where the name stops, so an amount never lands inside "pork chops"."""
    end = mention.end
    while (
        end < len(spans)
        and (spans[end][0] in names or spans[end][0] in _STILL_THE_FOOD)
        and text[spans[end - 1][2] : spans[end][1]] in (" ", "-")
    ):
        end += 1
    return end


def _is_something_else(spans: list[tuple[str, int, int]], end_word: int, text: str, start: int, end: int) -> bool:
    if text[end : end + 1] == "-" and text[end + 1 : end + 2].isalpha():
        return True  # "tomato-based"
    at = end
    for word, word_start, word_end in spans[end_word : end_word + 2]:
        if text[at:word_start] != " ":
            break
        if word in _NOT_THE_FOOD:
            return True
        if not word.endswith("ing"):  # "garlic dipping sauce"
            break
        at = word_end
    return bool(_VERB_OBJECT.match(text, end)) and not _THE.search(text[max(0, start - 6) : start])


def _states_amount(before: str, after: str) -> bool:
    bracketed = _BRACKETED.match(after)
    if bracketed and _AMOUNT.search(_NOT_AN_AMOUNT.sub(" ", bracketed[1])):
        return True
    # Times and sizes go first, or "1 to 2 minutes" would leave its 1 behind.
    return bool(_AMOUNT.search(_NEW_THOUGHT.split(_NOT_AN_AMOUNT.sub(" ", before))[-1]))


def _is_part(before: str, after: str) -> bool:
    if _HELD_BACK.match(after):
        return True
    since = _PART_ENDS.split(before)[-1]
    found = list(_PART.finditer(since))
    return bool(found) and len(_DETERMINER.findall(since, found[-1].start())) <= 1


# -------------------------------------------------------------------- placing


def _whole_amounts(named: list[_Named], amounts: dict[uuid.UUID, str]) -> list[tuple[_Named, str]]:
    """Each food's amount on the first mention of it, unless anything the
    method says about it means that isn't the whole story."""
    first: dict[uuid.UUID, _Named] = {}
    unsure = {food.ingredient_id for food in named if food.states_amount or food.is_part}
    for food in named:
        if food.ingredient_id in amounts and food.ingredient_id not in unsure:
            first.setdefault(food.ingredient_id, food)
    return [(food, amounts[food.ingredient_id]) for food in first.values()]


def _step_amounts(
    named: list[_Named], words: list[str], whole: dict[uuid.UUID, str], steps: list[CookStep]
) -> list[tuple[_Named, str]]:
    """An assistant's amounts, each on the words its step was written from.
    A reworded step can't be found in the method; then only a food used all
    at once is safe to place, and it goes where matching would put it."""
    placed: dict[tuple[int, int], tuple[_Named, str]] = {}
    given: dict[uuid.UUID, list[str]] = defaultdict(list)
    settled: set[uuid.UUID] = set()
    by_food: dict[uuid.UUID, list[_Named]] = defaultdict(list)
    for food in named:
        by_food[food.ingredient_id].append(food)
    for step, span in zip(steps, _find_steps(words, steps), strict=True):
        for ingredient in step.ingredients:
            if not ingredient.amount:
                continue
            given[ingredient.ingredient_id].append(ingredient.amount)
            if span is None:
                continue
            mention = next((m for m in by_food[ingredient.ingredient_id] if span[0] <= m.word < span[1]), None)
            if mention is None:
                continue
            settled.add(ingredient.ingredient_id)
            if not mention.states_amount and _fold(ingredient.amount) not in _fold(mention.before):
                placed.setdefault((mention.line, mention.at), (mention, ingredient.amount))
    all_at_once = {
        food: amount
        for food, amount in whole.items()
        if food not in settled and [_fold(a) for a in given[food]] == [_fold(amount)]
    }
    return [*placed.values(), *_whole_amounts(named, all_at_once)]


def _fold(amount: str) -> str:
    return "".join(amount.lower().split())


def _find_steps(words: list[str], steps: list[CookStep]) -> list[tuple[int, int] | None]:
    """The run of the method's words each step was written from, in order."""
    method = " " + " ".join(words) + " "
    starts: list[int] = []
    position = 0
    for word in words:
        starts.append(position)
        position += len(word) + 1
    spans: list[tuple[int, int] | None] = []
    cursor = 0
    for step in steps:
        wanted = [word for word, _, _ in word_spans(step.text)]
        found = method.find(" " + " ".join(wanted) + " ", cursor) if wanted else -1
        if found < 0:
            spans.append(None)
            continue
        first = bisect_left(starts, found)
        spans.append((first, first + len(wanted)))
        cursor = found + sum(len(word) + 1 for word in wanted)
    return spans
