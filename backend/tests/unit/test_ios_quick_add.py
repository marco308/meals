"""The words the iPhone app's quick add reads as a unit are this server's (#338).

`QuantityParser` in `ios/Meals/Meals/Models/Quantity.swift` turns "2 tins
tomatoes" into an amount, a unit and a name, offline, so it needs its own copy
of the vocabulary in `app/services/units.py`. A word missing there stays in the
name ("2 punnets strawberries" becomes two of "punnets strawberries"); a word
that is no unit at all turns "2 red onions" into 2 reds of onion.

There is no iOS job in CI, so the Swift set is read here, like
`test_ios_units.py` reads the units the app refuses.
"""

import re
from pathlib import Path

from app.services.units import (
    BANNED_UNITS,
    CONTAINER_UNITS,
    INGEST_CONVERSIONS,
    METRIC_UNITS,
    NATURAL_UNITS,
    SPOON_UNITS,
    UNIT_SYNONYMS,
    singularize,
    unit_forms,
)

QUANTITY = Path(__file__).resolve().parents[3] / "ios" / "Meals" / "Meals" / "Models" / "Quantity.swift"

# "gallons" and "quarts": the API bans only the singular, so they are not in
# the app's `rejected`, but nobody types them meaning part of a food's name.
UNBANNED_PLURALS = {
    unit for unit in INGEST_CONVERSIONS if unit not in BANNED_UNITS and singularize(unit) in BANNED_UNITS
}

SERVER = (
    set(METRIC_UNITS)
    | set(SPOON_UNITS)
    | unit_forms(NATURAL_UNITS | CONTAINER_UNITS)
    | set(UNIT_SYNONYMS)
    | {"item", "items"}
    | UNBANNED_PLURALS
)


def _known() -> set[str]:
    """`MealsUnits.known`, read out of the Swift literal."""
    text = QUANTITY.read_text(encoding="utf-8")
    match = re.search(r"static let known: Set<String> = \[(.*?)\n\s*\]", text, re.DOTALL)
    assert match, "MealsUnits.known is no longer where this test reads it; it is checking nothing"
    return set(re.findall(r'"([^"]+)"', match.group(1)))


def test_quick_add_knows_every_unit_the_server_does():
    missing = sorted(SERVER - _known())
    assert not missing, f"MealsUnits.known in Quantity.swift lacks {missing}: quick add would leave them in the name"


def test_quick_add_takes_no_other_word_for_a_unit():
    extra = sorted(_known() - SERVER)
    assert not extra, f"MealsUnits.known has {extra}, which app/services/units.py does not list as units"


def test_banned_units_are_read_as_units_from_the_refused_list():
    """They must reach the check that quotes the conversion, not the name."""
    assert not _known() & set(BANNED_UNITS), "banned units belong in MealsUnits.rejected alone"
    assert "known.contains(word) || rejected[word] != nil" in QUANTITY.read_text(encoding="utf-8")
