"""Pydantic models for API payloads and internal pipeline state."""

from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional, Union, Literal

from pydantic import AfterValidator, AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from recipe_wrangler.utils.food_ontology import normalize_allergen_names

#: Allergen names as callers send them, folded to the canonical identifiers
#: the graph and the index carry (``milk``, ``tree_nut``, ``sulphites`` ...).
#: Applied on every request field that names allergens, so a profile that
#: says "dairy" or "nuts" excludes something instead of silently nothing.
CanonicalAllergens = Annotated[List[str], AfterValidator(normalize_allergen_names)]

# --------------------------------------------------------------------------- #
# Input limits (RW-5). Every free-text field and list had none: a multi-MB
# recipe went whole to the parse model, and a list of 100k strings went whole
# to Elasticsearch. The numbers are generous next to what any real client
# sends (FoodChat truncates pasted recipes to 2,000 characters; the corpus is
# ~7.6k recipes), so only abuse reaches them.
# --------------------------------------------------------------------------- #
MAX_RECIPE_TEXT_CHARS = 20_000
MAX_QUESTION_CHARS = 1_000
MAX_TITLE_CHARS = 300
MAX_LIST_ITEMS = 100
MAX_ITEM_CHARS = 500
MAX_INSTRUCTION_CHARS = 4_000
MAX_URL_CHARS = 2_048
MAX_ID_CHARS = 200
#: Whole-corpus bulk operations by id stay possible: the corpus is ~7.6k.
MAX_BULK_IDS = 10_000
#: Elasticsearch's result window on the recipes index (catalog/es_schema).
MAX_RESULT_WINDOW = 100_000


def bounded_lists(
    model: BaseModel,
    *,
    max_items: int = MAX_LIST_ITEMS,
    max_chars: int = MAX_ITEM_CHARS,
    skip: tuple[str, ...] = (),
) -> BaseModel:
    """Refuse oversized lists of strings on any field of ``model``.

    One validator over every list field rather than a constraint per field:
    a field added later is covered on the day it is added.
    """
    for name in type(model).model_fields:
        if name in skip:
            continue
        value = getattr(model, name, None)
        if not isinstance(value, list):
            continue
        if len(value) > max_items:
            raise ValueError(f"{name}: at most {max_items} entries")
        for item in value:
            if isinstance(item, str) and len(item) > max_chars:
                raise ValueError(f"{name}: entries are at most {max_chars} characters")
    return model


def http_url(value: Optional[str]) -> Optional[str]:
    """An http(s) URL or nothing. ``javascript:`` and ``file:`` are not images."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > MAX_URL_CHARS:
        raise ValueError(f"URLs are at most {MAX_URL_CHARS} characters")
    if not text.lower().startswith(("http://", "https://")):
        raise ValueError("only http:// and https:// URLs are accepted")
    return text

from recipe_wrangler.utils.es_recipe_evidence import recipe_allergen_fields
from recipe_wrangler.matching.portions.core import PortionInput


class IngredientProfile(BaseModel):
    # extra="allow": this model silently dropped every field the nutrition
    # calculator added after it was written (sodium/sugar/saturated-fat/fibre/
    # energy, per-100g variants, weight_capped/original_weight_g, ...) because
    # validate_assignment on RecipeState.ingredients coerces each dict through
    # this schema on model_dump(). Explicitly listing fields here just repeats
    # the mistake for the next one added to nutritional_calculator.py's detail
    # dict. Found 2026-09-17: recompute_all_profiles.py wrote 6,972 recipes'
    # nutrition_profiling_details missing exactly those fields.
    model_config = ConfigDict(extra="allow")

    name: Optional[str] = None
    measurement: Optional[str] = None
    weight_g: float = 0.0

    source: Optional[str] = None
    canonical_food_id: Optional[str] = None
    matched_nutritional_ingredient: Optional[str] = None
    protein_per_100g: Optional[float] = None
    carbs_per_100g: Optional[float] = None
    fat_per_100g: Optional[float] = None
    protein_g: Optional[float] = None
    carbs_g: Optional[float] = None
    fat_g: Optional[float] = None
    distance: Optional[float] = None
    sustainability_ingredient: Optional[str] = None
    matched_sustainability_ingredient: Optional[str] = None
    sustainability_weight_g: Optional[float] = None
    cf_val: Optional[float] = Field(default=None, description="Carbon footprint value")
    sustainability_distance: Optional[float] = None
    contribution: Optional[float] = None


class RecipeState(BaseModel):
    model_config = ConfigDict(extra="allow", validate_assignment=True)

    raw_recipe: Optional[str] = None
    title: Optional[str] = None
    region: Optional[str] = None

    # DEPRECATED (kept optional for upstream nodes)
    ingredient_names: List[str] = Field(default_factory=list)
    ingredient_match_names: List[str] = Field(default_factory=list)
    ingredient_original_texts: List[str] = Field(default_factory=list)
    measurements: List[str] = Field(default_factory=list)
    portion_inputs: Optional[List[PortionInput]] = None
    weights: Union[List[float], Dict[str, Any]] = Field(default_factory=list)

    # NEW canonical container
    ingredients: List[IngredientProfile] = Field(default_factory=list)

    debug: bool = False
    directions: List[str] = Field(default_factory=list)
    total_time: Optional[float] = None
    tags: List[str] = Field(default_factory=list)
    allergens: List[str] = Field(default_factory=list)
    allergen_evidence: List[Dict[str, Any]] = Field(default_factory=list)

    sustainability_per_kg: Optional[float] = None
    total_sustainability: Optional[float] = None
    total_sustainability_per_serving: Optional[float] = None
    sustainability_details: List[Dict[str, Any]] = Field(default_factory=list)
    sustainability_serves: Optional[float] = None
    sustainability_profiling_details: Optional[List[Dict[str, Any]]] = None
    sustainability_profiling_debug: Optional[Dict[str, Any]] = None
    total_protein_g: Optional[float] = None
    total_fat_g: Optional[float] = None
    total_carbohydrate_g: Optional[float] = None
    total_energy_kcal: Optional[float] = None

    profiling_totals: Dict[str, Optional[float]] = Field(default_factory=dict)
    full_profile: Dict[str, Any] = Field(default_factory=dict)
    pipeline_trace: Dict[str, Any] = Field(default_factory=dict)
    cost_profile: Dict[str, Any] = Field(default_factory=dict)
    nutri_score: Optional[Dict[str, Any]] = None
    nutri_score_breakdown: Optional[Dict[str, Any]] = None
    nutri_score_color: Optional[str] = None
    nutri_score_source: Optional[str] = None

    # optional inputs if available
    serves: Optional[float] = None
    trusted_serves: Optional[float] = Field(default=None, gt=0)
    serving_size_g: Optional[float] = None
    min_similarity: Optional[float] = None

    # set by the profiling nodes (declared so they survive the LangGraph merge)
    nutrition_source: Optional[str] = None
    nutritional_source: Optional[str] = None
    nutrition_source_key: Optional[str] = None
    nutrition_serves: Optional[float] = None
    nutritional_totals: Optional[Dict[str, Any]] = None
    nutritional_details: Optional[List[Dict[str, Any]]] = None
    nutrition_completeness: Optional[Dict[str, Any]] = None
    matching_metadata: Optional[Dict[str, Any]] = None

    # profiling quality flags (set by Recipe_Profiling_Node)
    serves_source: Optional[str] = None            # "given" | "estimated"
    weights_capped: Optional[bool] = None          # True if implausibly-inflated weights were trimmed
    nutrition_coverage: Optional[float] = None     # fraction of recipe weight that got a nutrition match
    nutrition_low_coverage: Optional[bool] = None  # True if nutrition_coverage < ~0.8
    sustainability_coverage: Optional[float] = None
    sustainability_low_coverage: Optional[bool] = None
    profiling_quality: Dict[str, Any] = Field(default_factory=dict)

    similar_recipes: List[Dict[str, Any]] = Field(default_factory=list)
    agent_decision: Optional[str] = None
    query: Optional[str] = None
    cypher: Optional[str] = None
    tag_list: List[str] = Field(default_factory=list)


class RecipeSearchRequest(BaseModel):
    """Incoming payload for the recipe search endpoint."""

    question: str = Field(
        default="",
        max_length=MAX_QUESTION_CHARS,
        description="Natural language recipe question. Empty text applies explicit filters without model extraction; an unconfigured request returns random landing recipes.",
    )
    exclude_allergens: CanonicalAllergens = Field(
        default_factory=list,
        description=(
            "Allergen names to exclude. Canonical identifiers are the EU groups "
            "(gluten, crustacean_shellfish, egg, fish, peanut, soy, milk, "
            "tree_nut, celery, mustard, sesame, sulphites, lupin, molluscs) plus "
            "wheat; common spellings such as 'dairy', 'nuts' or 'shellfish' "
            "are folded to them."
        ),
    )
    diet_tags: List[str] = Field(
        default_factory=list,
        description="Member dietary groups (e.g. ['vegan']) applied as hard filters, together "
                    "with any diet stated in the question or `require_diet_tags`.",
    )
    preferred_ingredients: List[str] = Field(
        default_factory=list,
        description="Soft preference boosts (e.g. member's liked ingredients) — reorder results, never filter.",
    )
    exclude_ingredients: List[str] = Field(
        default_factory=list,
        description=(
            "Ingredient names that must not appear (e.g. the member's disliked foods). "
            "Applied alongside whatever the question itself excludes, and kept on a "
            "title-only search like allergens are."
        ),
    )
    region: Optional[str] = Field(
        default=None,
        max_length=8,
        description="Region whose nutri-score the result cards carry: IE, HU, SI, or EU (default).",
    )
    # Facets the caller selected in the UI, alongside the question.
    #
    # Hard filters, and they take precedence over anything inferred from the
    # question text. A click is a deliberate statement; a word scanned out of a
    # sentence is a guess. Without these, selecting a cuisine while a search box
    # holds text silently did nothing — the question path ignored every sidebar
    # filter except allergens.
    dish_types: List[str] = Field(
        default_factory=list,
        description="Course/dish-type filter selected by the caller (e.g. ['main-dish']).",
    )
    sources: List[str] = Field(
        default_factory=list,
        description="Restrict to these recipe collections (e.g. ['myplate']).",
    )
    cuisines: List[str] = Field(
        default_factory=list,
        description="Cuisine filter selected by the caller (e.g. ['italian']).",
    )
    moods: List[str] = Field(
        default_factory=list,
        description="Eating-occasion filter (e.g. ['comfort', 'quick']).",
    )
    flavor_profiles: List[str] = Field(
        default_factory=list,
        description="Dominant-taste filter (e.g. ['spicy']).",
    )
    food_groups: List[str] = Field(
        default_factory=list,
        description="Coarse ingredient-category filter (e.g. ['fish']).",
    )
    convenience: List[str] = Field(
        default_factory=list,
        description="Derived convenience tags (quick and/or simple).",
    )
    nutrition_claims: List[str] = Field(
        default_factory=list,
        description="Rule-derived nutrition claims (e.g. ['high_protein']).",
    )
    nutri_scores: List[Literal["A", "B", "C", "D", "E"]] = Field(
        default_factory=list,
        description="Nutri-Score grades required in the selected region.",
    )
    require_diet_tags: List[str] = Field(
        default_factory=list,
        description="Diet groups the recipe must carry — a hard filter, merged with "
                    "the member's profile `diet_tags`. Use this for a diet the caller "
                    "explicitly chose.",
    )
    include_disabled: bool = Field(
        default=False,
        description="When true, disabled (soft-deleted) recipes appear in results — "
                    "console/admin use only, gated upstream in wisefood-api. Without "
                    "it an expert could not find a withdrawn recipe by name, only by "
                    "browsing the unfiltered list.",
    )
    limit: Optional[int] = Field(
        default=None,
        ge=1,
        le=100,
        description="Page size. Omit to let the question decide — 'give me five "
                    "quick dinners' sets its own limit, and a caller that always "
                    "sent one would override that.",
    )
    offset: Optional[int] = Field(
        default=None,
        ge=0,
        le=MAX_RESULT_WINDOW,
        description="Results to skip. Paired with `limit` this makes the question "
                    "path paginate like parameter search; without it a text query "
                    "returns one page and no way to reach the rest.",
    )

    @model_validator(mode="after")
    def _limits(self):
        return bounded_lists(self)


class RecipeSearchResponse(BaseModel):
    """Normalized response envelope for recipe search results."""

    results: Union[List[Dict[str, Any]], str]
    steps: List[str]
    cypher_statement: str


class RecipeSearchFilters(BaseModel):
    """Explicit parameterized filters for deterministic recipe search."""

    include_ingredients: List[str] = Field(default_factory=list)
    exclude_ingredients: List[str] = Field(default_factory=list)
    exclude_allergens: CanonicalAllergens = Field(default_factory=list)
    diet_tags: List[str] = Field(default_factory=list)
    preferred_ingredients: List[str] = Field(
        default_factory=list,
        description=(
            "Soft preference boosts (e.g. the member's liked foods): recipes naming "
            "one rank higher, none are filtered out. Only reorders the default "
            "browse order; an explicit sort_by wins."
        ),
    )
    sources: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("sources", "source"),
    )
    dish_types: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("dish_types", "dish_type"),
    )
    # Annotation facets, matching the aggregations returned alongside results.
    # Values come from closed vocabularies in `catalog.vocabularies`; an unknown
    # value simply matches nothing rather than erroring, which is the right
    # behaviour for a filter the client built from a facet it was handed.
    cuisines: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("cuisines", "cuisine"),
    )
    moods: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("moods", "mood"),
    )
    flavor_profiles: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("flavor_profiles", "flavor_profile"),
    )
    food_groups: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("food_groups", "food_group"),
    )
    convenience: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("convenience", "convenience_tag"),
    )
    nutrition_claims: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("nutrition_claims", "nutrition_claim"),
    )
    nutri_scores: List[Literal["A", "B", "C", "D", "E"]] = Field(
        default_factory=list,
        validation_alias=AliasChoices("nutri_scores", "nutri_score"),
    )
    region: Literal["IE", "HU", "EU", "SI"] = "EU"
    max_duration_minutes: Optional[int] = None
    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=MAX_RESULT_WINDOW)
    sort_by: Optional[Literal["title_asc", "title_desc", "time_asc", "time_desc", "random"]] = None
    include_facets: bool = Field(default=False)
    include_total: bool = Field(default=True)
    include_disabled: bool = Field(
        default=False,
        description="When true, disabled (soft-deleted) recipes appear in results — console/admin use only.",
    )

    @field_validator("dish_types", mode="before")
    @classmethod
    def _coerce_dish_types(cls, value):  # noqa: N805
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [value]
        return value

    @field_validator("sources", mode="before")
    @classmethod
    def _coerce_sources(cls, value):  # noqa: N805
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [value]
        return value

    @field_validator(
        "cuisines", "moods", "flavor_profiles", "food_groups",
        "convenience", "nutrition_claims", "nutri_scores", mode="before",
    )
    @classmethod
    def _coerce_facets(cls, value):  # noqa: N805
        """Accept a bare string as a one-element list.

        Same tolerance the singular aliases imply: a caller writing
        ``{"cuisine": "italian"}`` means one cuisine, and rejecting it as "not a
        list" is a validation error that teaches nothing.
        """
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [value]
        return value

    @model_validator(mode="after")
    def _limits(self):
        return bounded_lists(self)


class ParseRecipeRequest(BaseModel):
    """Incoming payload carrying raw recipe text to parse."""

    raw_recipe: str = Field(..., min_length=1, description="Unstructured recipe text")


class ParseRecipeResponse(BaseModel):
    """Structured representation returned by the parse tool."""

    title: str
    ingredient_names: List[str]
    measurements: List[str]
    directions: List[str]
    total_time: Optional[float] = None


class RecipeScaleRequest(BaseModel):
    """Rewrite a recipe's measurements for a different serving count.

    Stateless on purpose: it takes the measurements rather than a recipe id,
    so a serving stepper never touches Elasticsearch or Neo4j and the caller
    can hold the result. Nutrition is deliberately absent -- per-serving
    values do not change when the serving count does (a serving is the same
    size either way) and totals are a linear multiply the caller can do.
    """

    measurements: List[str] = Field(
        ...,
        max_length=200,
        description="Measurement strings in recipe order, e.g. ['2 cups', '1 tbsp'].",
    )
    from_serves: float = Field(
        ..., gt=0, le=1000, description="The serving count the measurements are written for."
    )
    to_serves: float = Field(
        ..., gt=0, le=1000, description="The serving count to rewrite them for."
    )


class RecipeScaleResponse(BaseModel):
    """Scaled measurements, index-aligned with the request."""

    from_serves: float
    to_serves: float
    factor: float
    measurements: List[str]


class RecipeProfileRequest(BaseModel):
    """Incoming payload for the recipe profiling endpoint."""

    raw_recipe: str = Field(
        ...,
        min_length=1,
        max_length=MAX_RECIPE_TEXT_CHARS,
        description="Unstructured recipe text to analyze",
    )
    region: Literal["IE", "HU", "EU", "SI"] = Field(
        default="IE",
        description="Country/region code used to select nutrition source: IE, HU, EU, or SI.",
    )
    persist_trace: bool = Field(
        default=False,
        description=(
            "Editors only (admin or expert): save the result as the stored profile of "
            "the catalogue recipe named by `recipe_id`. Ignored for anyone else, and "
            "never matched by title. Leave off for a user's own recipe."
        ),
    )
    recipe_id: Optional[str] = Field(
        default=None,
        max_length=MAX_ID_CHARS,
        description="With persist_trace: the catalogue recipe the profile is saved over.",
    )
    serves: Optional[float] = Field(
        default=None,
        gt=0,
        description="Trusted serving count to use instead of the parser's inferred serving count.",
    )
    annotate: bool = Field(
        default=True,
        description="Add Groq-derived course_types, cuisines, flavor_profiles and moods (ES field names) at top level.",
    )
    parse_only: bool = Field(
        default=False,
        description=(
            "When true, skip weight estimation and nutrition profiling. "
            "Returns only the parsed title, ingredient_names, measurements, directions, total_time, and serves."
        ),
    )


class RecipeProfileResponse(RecipeState):
    """Response payload returned by the profiling endpoint."""

    message: str = "Success"


class RecipeUpdateRequest(BaseModel):
    """Payload for patching an existing recipe. All fields are optional."""

    instructions: Optional[List[str]] = None
    image_url: Optional[str] = Field(default=None, max_length=MAX_URL_CHARS)
    source_id: Optional[str] = Field(default=None, max_length=MAX_ID_CHARS)
    expert_recipe: Optional[bool] = None
    title: Optional[str] = Field(default=None, max_length=MAX_TITLE_CHARS)
    allergens: Optional[CanonicalAllergens] = Field(
        default=None,
        description="Replace this recipe's declared positive allergens. An empty list clears only these declarations; detected ingredient conflicts remain.",
    )
    tags: Optional[List[str]] = None
    duration: Optional[float] = Field(default=None, gt=0, le=100_000)
    seasonality: Optional[List[Literal["autumn", "summer", "spring", "winter"]]] = None

    @field_validator("image_url")
    @classmethod
    def _http_image_url(cls, value):  # noqa: N805
        return http_url(value) if value else value

    @model_validator(mode="after")
    def _limits(self):
        bounded_lists(self, skip=("instructions",))
        return bounded_lists(self, max_items=200, max_chars=MAX_INSTRUCTION_CHARS)


class RecipeUpdateResponse(BaseModel):
    recipe_id: str
    updated_fields: List[str]
    tags: List[str] = Field(default_factory=list)
    allergens: List[str] = Field(default_factory=list)
    allergen_uncertainty: bool = True
    allergen_assessment: Dict[str, Any] = Field(
        default_factory=lambda: recipe_allergen_fields()["allergen_assessment"]
    )
    message: str = "Recipe updated successfully"


class RecipeDisableRequest(BaseModel):
    """Payload for disabling a single recipe (soft delete)."""

    reason: Optional[str] = Field(default=None, max_length=500)


class RecipeBulkStatusRequest(BaseModel):
    """Payload for bulk disable/enable by explicit recipe IDs."""

    recipe_ids: List[str] = Field(..., min_length=1, max_length=MAX_BULK_IDS)
    reason: Optional[str] = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _limits(self):
        return bounded_lists(self, max_items=MAX_BULK_IDS, max_chars=MAX_ID_CHARS)


class RecipeDisableByQueryRequest(RecipeSearchFilters):
    """Bulk disable every recipe matching the given search filters.

    Refuses an unconstrained query unless ``allow_unfiltered`` is set — a
    typo'd empty body must not disable the whole corpus.
    """

    reason: Optional[str] = Field(default=None, max_length=500)
    allow_unfiltered: bool = Field(default=False)
    confirm: Optional[str] = Field(
        default=None,
        max_length=64,
        description="With allow_unfiltered (admins only): must be 'disable-every-recipe'.",
    )


class RecipeStatusResponse(BaseModel):
    """Result of a disable/enable operation."""

    status: Literal["active", "disabled"]
    requested: int
    updated: int
    recipe_ids: List[str] = Field(
        default_factory=list,
        description="Resolved canonical IDs that changed (omitted beyond 1000 for bulk ops).",
    )
    es_sync: Dict[str, Dict[str, int]] = Field(default_factory=dict)
    message: str = "Recipe status updated"


class RecipeCreateRequest(BaseModel):
    """Payload for creating a new user recipe."""

    title: str = Field(..., min_length=1, max_length=MAX_TITLE_CHARS)
    ingredients: List[str] = Field(..., min_length=1, description="Raw ingredient strings e.g. '1 cup flour'")
    instructions: List[str] = Field(default_factory=list)
    duration: float = Field(..., gt=0, le=100_000, description="Total cooking time in minutes")
    serves: float = Field(..., gt=0, le=1_000)
    region: Literal["IE", "HU", "EU", "SI"] = Field(
        default="IE",
        description="Nutrition source region — IE, HU, EU, or SI.",
    )
    image_url: Optional[str] = Field(default=None, max_length=MAX_URL_CHARS)
    url: Optional[str] = Field(
        default=None,
        max_length=MAX_URL_CHARS,
        description="Original source page for a recipe imported from the web.",
    )
    source_id: Optional[str] = Field(default=None, max_length=MAX_ID_CHARS, description="UUID of the source from the sources microservice")
    expert_recipe: bool = Field(default=False, description="Whether this recipe has been reviewed and annotated by a nutrition expert")
    tags: List[str] = Field(default_factory=list, description="User-supplied diet/category tags")
    allergens: CanonicalAllergens = Field(
        default_factory=list,
        description="User-supplied allergen labels, folded to the canonical EU identifiers",
    )
    seasonality: List[Literal["autumn", "summer", "spring", "winter"]] = Field(
        default_factory=list,
        description="Source/user-provided seasons; leave empty when unknown.",
    )
    protein_g: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total protein (grams) for the whole recipe.",
    )
    carbohydrate_g: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total carbohydrate (grams) for the whole recipe.",
    )
    fat_g: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total fat (grams) for the whole recipe.",
    )
    energy_kcal: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total energy (kcal) for the whole recipe.",
    )
    sugar_g: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total sugar (grams) for the whole recipe.",
    )
    saturated_fat_g: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total saturated fat (grams) for the whole recipe.",
    )
    sodium_mg: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total sodium (milligrams) for the whole recipe.",
    )
    fibre_g: Optional[float] = Field(
        default=None,
        ge=0,
        description="Optional manual total fibre (grams) for the whole recipe.",
    )

    @field_validator("image_url", "url")
    @classmethod
    def _http_urls(cls, value):  # noqa: N805
        return http_url(value)

    @model_validator(mode="after")
    def _limits(self):
        bounded_lists(self, skip=("instructions",))
        return bounded_lists(self, max_items=200, max_chars=MAX_INSTRUCTION_CHARS)


class RecipeCreateResponse(BaseModel):
    """Confirmation returned after a new recipe is created."""

    recipe_id: str
    allergen_uncertainty: bool = True
    allergen_assessment: Dict[str, Any] = Field(
        default_factory=lambda: recipe_allergen_fields()["allergen_assessment"]
    )
    allergens: List[str] = Field(default_factory=list)
    allergen_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    message: str = "Recipe created successfully"


class RecipeUrlRequest(BaseModel):
    """Preview or import one public schema.org Recipe URL."""

    url: str = Field(..., min_length=8, max_length=MAX_URL_CHARS)
    region: Literal["IE", "HU", "EU", "SI"] = "IE"


class RecipeSubstituteRequest(BaseModel):
    """Payload for the ingredient substitution endpoint."""

    ingredient: str = Field(..., min_length=1, max_length=MAX_ITEM_CHARS, description="Name of the ingredient to substitute")
    region: Literal["IE", "HU", "EU", "SI"] = Field(
        default="IE",
        description="Nutrition source region for the re-profiling step",
    )


class RecipeSubstituteResponse(BaseModel):
    """Response from the ingredient substitution endpoint."""

    original_ingredient: str
    substitute: str
    substitution_source: Literal["graph_direct", "foodon_taxonomy"]
    candidates: List[str]
    modified_recipe_profile: Dict[str, Any]


class RecipeCardResponse(BaseModel):
    """Slim recipe representation for card/list rendering — no nutrition data."""

    recipe_id: Optional[str]
    suitable_for: List[str] = Field(default_factory=list)
    consumer_suitability: List[Dict[str, Any]] = Field(default_factory=list)
    allergen_uncertainty: bool = True
    allergen_assessment: Dict[str, Any] = Field(
        default_factory=lambda: recipe_allergen_fields()["allergen_assessment"]
    )
    title: Optional[str]
    url: Optional[str] = None
    source: Optional[str] = None
    source_id: Optional[str] = None
    expert_recipe: bool = False
    image_url: Optional[str] = None
    duration: Optional[float] = None
    serves: Optional[float] = None
    cost_category: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    nutri_score_label: Optional[str] = None
    nutri_score_color: Optional[str] = None
    status: str = "active"


class RecipeDetailResponse(BaseModel):
    """Detailed recipe representation from Elasticsearch plus stored profiles."""

    recipe_id: Optional[str]
    suitable_for: List[str] = Field(default_factory=list)
    consumer_suitability: List[Dict[str, Any]] = Field(default_factory=list)
    allergen_uncertainty: bool = True
    allergen_assessment: Dict[str, Any] = Field(
        default_factory=lambda: recipe_allergen_fields()["allergen_assessment"]
    )
    title: Optional[str]
    url: Optional[str] = None
    source: Optional[str] = None
    source_id: Optional[str] = None
    expert_recipe: bool = False
    image_url: Optional[str] = None
    edited: Optional[bool] = None
    status: str = "active"
    disabled_reason: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    allergens: List[str] = Field(default_factory=list)
    allergen_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    course_types: List[str] = Field(default_factory=list)
    # Backward-compatible alias used by existing FoodChat clients.
    dish_types: List[str] = Field(default_factory=list)
    diet_tags: List[str] = Field(default_factory=list)
    nutrition_claims: List[str] = Field(default_factory=list)
    seasonality: List[str] = Field(default_factory=list)
    food_groups: List[str] = Field(default_factory=list)
    cuisines: List[str] = Field(default_factory=list)
    moods: List[str] = Field(default_factory=list)
    flavor_profiles: List[str] = Field(default_factory=list)
    convenience: List[str] = Field(default_factory=list)
    ingredients: List[Dict[str, Any]]
    instructions: List[str]
    duration: Optional[float]
    serves: Optional[float]
    cost_category: Optional[str] = None
    # Approximate raw weight of one serving, in grams. None whenever any
    # ingredient weight is missing, rather than a total that silently omits it.
    serving_weight_g: Optional[float] = None
    # "per_serving" when the per-serving figures are real; "unknown" when the
    # serving count is missing, in which case they are absent rather than the
    # whole recipe's totals wearing a per-serving label.
    nutrition_basis: Optional[str] = None
    total_kcal_per_serving: Optional[float] = None
    total_protein_g_per_serving: Optional[float] = None
    total_carbs_g_per_serving: Optional[float] = None
    total_fat_g_per_serving: Optional[float] = None
    total_fiber_g_per_serving: Optional[float] = None
    total_sugar_g_per_serving: Optional[float] = None
    total_sodium_mg_per_serving: Optional[float] = None
    total_cholesterol_mg_per_serving: Optional[float] = None
    nutri_score: Optional[float] = None
    nutri_score_label: Optional[str] = None
    nutri_score_color: Optional[str] = None
    total_nutrients: Optional[Dict[str, Any]] = None
    total_nutrients_per_serving: Optional[Dict[str, Any]] = None
    nutri_score_breakdown: Optional[Dict[str, Any]] = None
    nutri_score_explanation: Optional[Dict[str, Any]] = None
    nutrition_source: Optional[str] = None
    has_ground_truth_nutrition: bool = False
    ground_truth_nutrition_source: Optional[str] = None
    ground_truth_nutrition: Optional[Dict[str, Any]] = None
    nutrition_profiling_details: Optional[List[Dict[str, Any]]] = None
    nutrition_profiling_debug: Optional[Dict[str, Any]] = None
    total_sustainability: Optional[float] = None
    total_sustainability_per_serving: Optional[float] = None
    sustainability_per_kg: Optional[float] = None
    sustainability_profiling_details: Optional[List[Dict[str, Any]]] = None
    sustainability_explanation: Optional[Dict[str, Any]] = None
    profiling_quality: Dict[str, Any] = Field(default_factory=dict)
    # Public cost output intentionally excludes internal EUR calculations.
    cost: Optional[List[Dict[str, Any]]] = None
    calculation_disclaimer: Optional[Dict[str, Any]] = None
    profiling_status: Optional[str] = None


class RecipeCardNutrition(BaseModel):
    """Slim recipe card enriched with per-serving macros.

    Consumed by FoodChat plan enrichment and edit-verification predicates.
    Macro fields are per serving and come from the nutrition store when a
    profile exists; they are ``null`` otherwise.
    """

    recipe_id: str
    allergen_uncertainty: bool = True
    allergen_assessment: Dict[str, Any] = Field(
        default_factory=lambda: recipe_allergen_fields()["allergen_assessment"]
    )
    title: Optional[str] = None
    image_url: Optional[str] = None
    duration: Optional[float] = None
    tags: List[str] = Field(default_factory=list)
    dish_types: List[str] = Field(default_factory=list)
    # Dietary labels remain visible; composition eligibility is represented by
    # suitable_for and the explicit three-state consumer_suitability fields.
    diet_tags: List[str] = Field(default_factory=list)
    allergens: List[str] = Field(default_factory=list)
    suitable_for: List[str] = Field(default_factory=list)
    consumer_suitability: List[Dict[str, Any]] = Field(default_factory=list)
    kcal_per_serving: Optional[float] = None
    protein_g_per_serving: Optional[float] = None
    carbs_g_per_serving: Optional[float] = None
    fat_g_per_serving: Optional[float] = None
    nutri_score_label: Optional[str] = None


class RecipeDetailsBatchRequest(BaseModel):
    """Batch recipe-details lookup payload for FoodChat plan enrichment."""

    recipe_ids: List[str] = Field(
        ...,
        min_length=1,
        max_length=30,
        description="Recipe ids to resolve (1-30 per call).",
    )
    region: Optional[str] = Field(
        default=None,
        description="Optional nutrition region selector: IE, HU, EU, or SI.",
    )

    @field_validator("recipe_ids")
    @classmethod
    def _validate_recipe_ids(cls, value):  # noqa: N805
        cleaned = [str(rid).strip() for rid in value]
        if any(not rid for rid in cleaned):
            raise ValueError("recipe_ids entries must be non-empty strings")
        return cleaned


class RecipeDetailsBatchResponse(BaseModel):
    """Batch details response. Unknown recipe ids are simply absent from ``results``."""

    results: Dict[str, RecipeCardNutrition] = Field(default_factory=dict)


class FoodChatUserProfile(BaseModel):
    allergies: List[str] = Field(default_factory=list)
    diet: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _limits(self):
        return bounded_lists(self, max_items=50, max_chars=100)


class NutritionProfile(BaseModel):
    """Macro target ranges per serving. All fields optional — only provided ranges are applied."""
    min_calories: Optional[float] = None
    max_calories: Optional[float] = None
    min_protein_g: Optional[float] = None
    max_protein_g: Optional[float] = None
    min_carbs_g: Optional[float] = None
    max_carbs_g: Optional[float] = None
    min_fat_g: Optional[float] = None
    max_fat_g: Optional[float] = None


class FoodChatConstraints(BaseModel):
    include_ingredients: List[str] = Field(default_factory=list)
    exclude_ingredients: List[str] = Field(default_factory=list)
    # Discovery facets. Soft preferences, not hard filters: a meal plan that
    # returns nothing because the member likes Thai food is worse than one that
    # leans Thai where it can. The candidate fetch applies them and relaxes them
    # if a slot would otherwise come back empty.
    #
    # These reach the planner only through the Elasticsearch-backed candidate
    # path — the annotations exist nowhere else, so the Neo4j path ignores them.
    cuisines: List[str] = Field(
        default_factory=list,
        description="Preferred cuisines, e.g. ['italian', 'thai']. Relaxed before "
                    "a slot is allowed to come back empty.",
    )
    moods: List[str] = Field(
        default_factory=list,
        description="Preferred eating occasions, e.g. ['comfort', 'quick'].",
    )
    flavor_profiles: List[str] = Field(
        default_factory=list,
        description="Preferred tastes, e.g. ['spicy', 'umami'].",
    )
    food_groups: List[str] = Field(
        default_factory=list,
        description="Food groups that should appear, e.g. ['fish', 'legumes'].",
    )
    max_duration_minutes: Optional[int] = Field(
        default=None,
        ge=1,
        description="Longest acceptable total time. FoodChat already collects a "
                    "cooking-time preference and previously could only phrase it "
                    "as prose for its grader; this makes it a real constraint.",
    )
    exclude_recipe_ids: List[str] = Field(default_factory=list)
    favorite_recipe_ids: List[str] = Field(
        default_factory=list,
        description=(
            "Recipe IDs the user has favorited. Soft ranking boost only — favorites "
            "float to the top of their meal slot but are never hard-filtered in; "
            "diet/allergen/exclusion filters still apply to them."
        ),
    )
    nutrition_profile: Optional[NutritionProfile] = None

    @model_validator(mode="after")
    def _limits(self):
        return bounded_lists(self, max_items=500, max_chars=MAX_ID_CHARS)


class FoodChatRequest(BaseModel):
    user_profile: FoodChatUserProfile = Field(default_factory=FoodChatUserProfile)
    constraints: FoodChatConstraints = Field(default_factory=FoodChatConstraints)
    quotas: Dict[str, int] = Field(default_factory=dict, description="e.g., {'breakfast': 5, 'lunch': 5, 'dinner': 5}")
    randomize: bool = Field(default=True, description="When true, sort by rand() for diversity across plan iterations")

    @field_validator("quotas")
    @classmethod
    def _bounded_quotas(cls, value):  # noqa: N805
        # Each slot is a graph traversal, and each quota becomes its fetch limit.
        if len(value) > 10:
            raise ValueError("quotas: at most 10 meal slots")
        for slot, quota in value.items():
            if len(str(slot)) > 64 or not 0 <= int(quota) <= 100:
                raise ValueError("quotas: slot names up to 64 characters, quotas 0-100")
        return value


class FoodChatNutrition(BaseModel):
    calories: Optional[float] = None
    protein_g: Optional[float] = None
    carbs_g: Optional[float] = None
    fat_g: Optional[float] = None


class FoodChatRecipeItem(BaseModel):
    recipe_id: str
    suitable_for: List[str] = Field(default_factory=list)
    consumer_suitability: List[Dict[str, Any]] = Field(default_factory=list)
    allergen_uncertainty: bool = True
    allergen_assessment: Dict[str, Any] = Field(
        default_factory=lambda: recipe_allergen_fields()["allergen_assessment"]
    )
    title: str
    ingredients: str
    directions: str
    dish_type: Optional[str] = None
    nutrition: Optional[FoodChatNutrition] = None


class FoodChatResponse(BaseModel):
    results: Dict[str, List[FoodChatRecipeItem]]
