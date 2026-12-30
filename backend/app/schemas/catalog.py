import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import IngredientLineIn
from app.services.aisles import AISLE_EMOJIS, is_valid_aisle
from app.services.values import VALUE_TIER_HINT, is_valid_value_tier


def _check_value_tier(value: str | None) -> str | None:
    """Shared by every schema that accepts a tier so the hint is identical."""
    if value is not None and not is_valid_value_tier(value):
        raise ValueError(f"unknown value tier '{value}'; {VALUE_TIER_HINT}")
    return value


class IngredientOut(BaseModel):
    id: uuid.UUID
    name: str
    aisle: str
    aisle_label: str
    is_staple: bool
    value_tier: str  # premium | budget | any — is the posh version worth it?
    value_tier_label: str
    value_note: str | None  # the household's reason, e.g. "cheap ones go bitter"


class IngredientUpdate(BaseModel):
    aisle: str | None = None
    is_staple: bool | None = None
    value_tier: str | None = None
    value_note: str | None = Field(default=None, max_length=200)

    @field_validator("aisle")
    @classmethod
    def _check_aisle(cls, value: str | None) -> str | None:
        if value is not None and not is_valid_aisle(value):
            raise ValueError(f"unknown aisle '{value}'; valid aisles are: {' '.join(AISLE_EMOJIS)}")
        return value

    @field_validator("value_tier")
    @classmethod
    def _check_tier(cls, value: str | None) -> str | None:
        return _check_value_tier(value)


class MergeIn(BaseModel):
    duplicate_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class MergeOut(BaseModel):
    ingredient: IngredientOut  # the survivor
    merged: int  # how many duplicates were folded into it


class DuplicateGroup(BaseModel):
    canonical_name: str
    keeper: IngredientOut  # the suggested survivor — merge the rest into this one
    duplicates: list[IngredientOut]


class UnfoldedIngredient(BaseModel):
    """One ingredient whose stored name is not its canonical form, with no
    twin to merge it with."""

    ingredient: IngredientOut
    canonical_name: str


class DuplicatesOut(BaseModel):
    groups: list[DuplicateGroup]
    unfolded: list[UnfoldedIngredient]


class RecipeLineOut(BaseModel):
    ingredient_id: uuid.UUID
    name: str
    aisle: str
    is_staple: bool
    value_tier: str
    value_note: str | None
    quantity: float | None
    unit: str | None  # canonical: g, ml or a natural unit
    display_unit: str | None = None  # "tsp"/"tbsp" when the line was written in spoons (Q28)
    display: str  # for cooking: small volumes in spoons
    raw: str | None


# What one recipe can hold. Ingestion reads the same numbers, so a page that
# says more is trimmed to fit rather than refused (services/catalog.py).
MAX_SERVINGS = 100
MAX_RECIPE_LINES = 100
#: What a tag is cut to — the same cut ingestion makes (services/catalog.py),
#: so a hand-submitted tag can hold no more than a parsed one (#261).
MAX_TAG_LENGTH = 50
# A year of minutes: past any real recipe, and far inside the int4 the columns
# are on Postgres. With no ceiling, a bigger number was accepted here and then
# failed the insert as a 500, which is the one reason to tighten a validation
# the additive-only contract would otherwise leave alone.
MAX_RECIPE_MINUTES = 525_600


def fit_tags(tags: list[str]) -> list[str]:
    """Strip, cut to MAX_TAG_LENGTH and drop blanks. Fitted rather than
    refused: the list was already capped but each string was not, and a
    client older than this rule must not start getting 422s for it."""
    fitted = (tag.strip()[:MAX_TAG_LENGTH].rstrip() for tag in tags)
    return [tag for tag in fitted if tag]


class RecipeCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    source_url: str | None = Field(default=None, max_length=1000)
    servings: int | None = Field(default=None, ge=1, le=MAX_SERVINGS)
    prep_minutes: int | None = Field(default=None, ge=0, le=MAX_RECIPE_MINUTES)
    cook_minutes: int | None = Field(default=None, ge=0, le=MAX_RECIPE_MINUTES)
    image_url: str | None = Field(default=None, max_length=1000)
    instructions: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    parse_source: Literal["manual", "ai"] = "manual"
    ingredients: list[IngredientLineIn] = Field(default_factory=list, max_length=MAX_RECIPE_LINES)

    @field_validator("source_url")
    @classmethod
    def _clean_source_url(cls, value: str | None) -> str | None:
        """The parse-once cache key (Q3), so it is stripped as /recipes/ingest
        strips it, and a blank one is no URL at all. Kept as "", it made every
        hand-typed recipe the same page: models often send "" through
        submit_recipe, and the second such recipe came back as the first."""
        if value is None:
            return None
        return value.strip() or None

    _fit_tags = field_validator("tags")(lambda cls, value: fit_tags(value))


class RecipeUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    servings: int | None = Field(default=None, ge=1, le=MAX_SERVINGS)
    prep_minutes: int | None = Field(default=None, ge=0, le=MAX_RECIPE_MINUTES)
    cook_minutes: int | None = Field(default=None, ge=0, le=MAX_RECIPE_MINUTES)
    image_url: str | None = Field(default=None, max_length=1000)
    instructions: str | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    ingredients: list[IngredientLineIn] | None = Field(default=None, max_length=MAX_RECIPE_LINES)

    _fit_tags = field_validator("tags")(lambda cls, value: None if value is None else fit_tags(value))


class StepIngredientOut(BaseModel):
    ingredient_id: uuid.UUID
    name: str
    # How much of it this step uses, as cooking text ("200 g", "half"). None
    # when the step uses it again without more of it, or no amount is known.
    amount: str | None


class RecipeStepOut(BaseModel):
    number: int  # 1-based, for "Step 3"
    section: str | None  # "For the sauce", when the method is in parts
    text: str
    spoken: str  # the step as it should be read aloud: "200 grams", not "200g"
    ingredients: list[StepIngredientOut]


class MethodPartOut(BaseModel):
    text: str
    amount: str | None = None  # shown in brackets straight after `text`: "100 ml"


class MethodLineOut(BaseModel):
    """One line of the method. Its parts' texts join up to the line exactly."""

    parts: list[MethodPartOut]


class RecipeOut(BaseModel):
    id: uuid.UUID
    title: str
    source_url: str | None
    servings: int | None
    prep_minutes: int | None
    cook_minutes: int | None
    image_url: str | None
    # True when image_url is a photo the household uploaded to this server
    # (PUT /recipes/{id}/photo) rather than a link to one hosted elsewhere:
    # what tells an editor to offer "Remove photo" instead of a URL field.
    image_uploaded: bool = False
    instructions: str | None
    tags: list[str]
    parse_source: str
    edited: bool
    created_at: datetime
    updated_at: datetime
    times_cooked: int
    last_cooked_at: datetime | None
    ingredients: list[RecipeLineOut]
    # Cook mode (Q29): the method as steps, each with the ingredients it uses.
    # steps_source says who decided which: "matched" (this server, by finding
    # names in the text) or "ai" (the household's assistant, via
    # PUT /recipes/{id}/steps). steps_fingerprint is what that PUT must quote.
    # steps_outdated means an assistant wrote steps for an earlier version of
    # this recipe, so matched ones are being served until it writes them again.
    steps: list[RecipeStepOut] = Field(default_factory=list)
    steps_source: Literal["matched", "ai"] = "matched"
    steps_fingerprint: str = ""
    steps_outdated: bool = False
    steps_requested_at: datetime | None = None
    # `instructions` for reading: its non-blank lines, cut where a food's
    # amount belongs (Q34). Derived on every read and never written back, so
    # send edits as `instructions`. Text in parts rather than offsets, because
    # clients count characters differently.
    method: list[MethodLineOut] = Field(default_factory=list)


class RecipeSummary(BaseModel):
    id: uuid.UUID
    title: str
    source_url: str | None
    servings: int | None
    prep_minutes: int | None
    cook_minutes: int | None
    # Carried on the summary too so a library listing can show thumbnails
    # without a detail fetch per row.
    image_url: str | None
    image_uploaded: bool = False
    tags: list[str]
    times_cooked: int
    last_cooked_at: datetime | None


class IngestIn(BaseModel):
    url: str = Field(min_length=1, max_length=1000)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return value


class IngestOut(BaseModel):
    recipe: RecipeOut
    cached: bool  # True when the URL was already in the library (parse once, reuse forever)


MAX_COOK_STEPS = 80


class StepIngredientIn(BaseModel):
    ingredient_id: uuid.UUID
    amount: str | None = Field(default=None, max_length=60)


class StepIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    section: str | None = Field(default=None, max_length=120)
    ingredients: list[StepIngredientIn] = Field(default_factory=list, max_length=MAX_RECIPE_LINES)


class StepsIn(BaseModel):
    """An assistant's cook-mode steps for one recipe (Q29)."""

    fingerprint: str = Field(min_length=1, max_length=32)
    steps: list[StepIn] = Field(min_length=1, max_length=MAX_COOK_STEPS)


class ReparseIn(BaseModel):
    """`force` is the household saying its own corrections may go (issue #54).
    Without it, a recipe marked `edited` is refused rather than overwritten."""

    force: bool = False
