"""Pydantic request/response models for the adaptation endpoints."""

from __future__ import annotations

import json
import os
from typing import Annotated, Any, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import ComparisonConstraints

#: More allergens than this is not a person's profile (there are 15 identifiers).
MAX_ALLERGENS = 30
MAX_ALLERGEN_CHARS = 64
#: A recipe has fewer lines than this; /simulate checks each against the recipe too.
MAX_EDITS = 100
#: The heaviest line a user may set in /simulate: 10 kg. 1e308 g once reached
#: round() as infinity and answered 500.
MAX_EDIT_GRAMS = 10_000
MAX_DIRECTIONS = 200
MAX_DIRECTION_CHARS = 4_000


def _analysis_max_bytes() -> int:
    try:
        return int(os.getenv("RW_ADAPT_ANALYSIS_MAX_BYTES", "2000000"))
    except ValueError:
        return 2_000_000


def adaptation_allergens(values: list[str] | None) -> list[str]:
    """A user's allergens as canonical identifiers, for the adaptation engines.

    The engines detect only the 15 canonical allergens (the EU groups plus
    wheat), so a name the vocabulary does not know can never match anything
    they find: it changes no answer. It used to be kept anyway, as part of the
    live-run key, so ``allergens=x1,x2,...`` could queue an unbounded backlog
    of identical runs (RW-4). Known names and aliases fold to their
    identifiers; unknown names are dropped, or refused with a 422 when
    ``RW_REJECT_UNKNOWN_ALLERGENS`` is set (the UI still forwards members'
    free-text allergies, so refusing is opt-in). Too many, or too long, is a 422.
    """
    from recipe_wrangler.utils.food_ontology import canonical_allergen_ids

    values = list(values or [])
    if len(values) > MAX_ALLERGENS:
        raise ValueError(f"at most {MAX_ALLERGENS} allergens")
    strict = os.getenv("RW_REJECT_UNKNOWN_ALLERGENS", "").strip().lower() in {"1", "true", "yes", "on"}
    out: list[str] = []
    unknown: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        if len(text) > MAX_ALLERGEN_CHARS:
            raise ValueError(f"allergen names are at most {MAX_ALLERGEN_CHARS} characters")
        ids = canonical_allergen_ids(text)
        if ids is None:
            unknown.append(text)
            continue
        out.extend(i for i in ids if i not in out)
    if unknown and strict:
        raise ValueError("unknown allergen: use one of the EU allergen groups (e.g. milk, gluten, tree_nut)")
    return out


AdaptationAllergens = Annotated[List[str], AfterValidator(adaptation_allergens)]


Region = Literal["IE", "HU", "EU", "SI"]
Mode = Literal[
    "nutrition",
    "sustainability",
    "cost",
    "reduce_quantity",
    "portion",
    "vegan",
    "vegetarian",
]


Goal = Literal["nutrition", "sustainability", "cost"]
AdaptMode = Literal["nutrition", "sustainability", "combined", "cost", "nutrition_cost", "sustainability_cost"]
GOAL_MODES = {frozenset({"nutrition"}): "nutrition", frozenset({"sustainability"}): "sustainability",
              frozenset({"nutrition", "sustainability"}): "combined", frozenset({"cost"}): "cost", frozenset({"nutrition", "cost"}): "nutrition_cost",
              frozenset({"sustainability", "cost"}): "sustainability_cost", frozenset({"nutrition", "sustainability", "cost"}): "combined"}


def resolve_goals(goals, mode, cost, default_mode):
    """(mode, cost) of a request. `goals` replaces `mode`; the cost goal means cost='cheaper', and without all
    three goals it has modes of its own, which never make the goal left out worse."""
    if goals is None:
        return mode or default_mode, cost
    if mode is not None:
        raise ValueError("send goals or mode, not both")
    if not goals:
        raise ValueError("goals is empty")
    if "cost" in goals:
        if cost == "same":
            raise ValueError("the cost goal means cheaper, not cost=same")
        cost = "cheaper"
    return GOAL_MODES[frozenset(goals)], cost


class EnhancementRequest(BaseModel):
    """Button-style request; evidence attestations are never public inputs."""

    model_config = ConfigDict(extra="forbid")
    region: Region
    mode: Literal["nutrition", "sustainability"] = "nutrition"
    goal_nutrients: List[str] = Field(default_factory=list, max_length=20,
        description="Optional energy, sugar, saturated_fats or sodium goals. Meaningful nutrient reductions may qualify within the same Nutri-Score grade.")
    constraints: ComparisonConstraints = Field(default_factory=ComparisonConstraints)


class SmallGainRequest(BaseModel):
    """Deterministic small-gain adaptation of one recipe in a regional profile; no model calls."""

    model_config = ConfigDict(extra="forbid")
    region: Region
    allergens: AdaptationAllergens = Field(default_factory=list, description="User's allergens (e.g. milk, gluten, nuts); no swap may contain them.")
    diet: Literal["vegan", "vegetarian", "pescatarian"] | None = Field(None, description="User's diet; no swap may break it.")


class AnalysedRecipeRequest(BaseModel):
    """Adaptation of a recipe we do not store: the caller sends back the /profile response it got for it."""

    model_config = ConfigDict(extra="forbid")
    mode: AdaptMode | None = Field(None, description="Default `combined`. Not with `goals`.")
    goals: list[Goal] | None = Field(None, description="What the user wants: nutrition, sustainability and/or cost (cheaper). Replaces `mode`; with cost, a goal left out does not get worse.")
    region: Region
    allergens: AdaptationAllergens = Field(default_factory=list, description="User's allergens; no swap may contain them.")
    diet: Literal["vegan", "vegetarian", "pescatarian"] | None = None
    cost: Literal["any", "same", "cheaper"] = "any"
    time: Literal["any", "same", "faster"] = "any"
    analysis: dict = Field(..., description="The unchanged response of POST /api/v1/recipes/profile, for the same region.")

    @field_validator("analysis")
    @classmethod
    def _bounded_analysis(cls, value):  # noqa: N805
        """The whole analysis is copied into the trace and hashed: bound it (RW-5)."""
        directions = value.get("directions")
        if isinstance(directions, list) and (
            len(directions) > MAX_DIRECTIONS
            or any(isinstance(d, str) and len(d) > MAX_DIRECTION_CHARS for d in directions)
        ):
            raise ValueError(f"analysis.directions: at most {MAX_DIRECTIONS} steps of {MAX_DIRECTION_CHARS} characters")
        # ingredients: the adapter refuses more than 100 lines itself ('analysis_incomplete').
        try:
            size = len(json.dumps(value, separators=(",", ":"), default=str))
        except (TypeError, ValueError):
            raise ValueError("analysis is not JSON") from None
        if size > _analysis_max_bytes():
            raise ValueError("analysis is too large; send the /profile response unchanged")
        return value

    @model_validator(mode="after")
    def _resolve(self):
        self.mode, self.cost = resolve_goals(self.goals, self.mode, self.cost, "combined")
        return self


class SimulationEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    position: int = Field(..., ge=0, le=10_000)
    op: Literal["swap", "grams", "remove"]
    candidate_id: Optional[str] = Field(None, max_length=200, description="For 'swap': a food from GET /simulate/foods.")
    weight_g: Optional[float] = Field(None, ge=0, le=MAX_EDIT_GRAMS, allow_inf_nan=False,
                                      description="New grams (at most 10 kg); a swap keeps the old weight when omitted.")


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: Region
    edits: List[SimulationEdit] = Field(default_factory=list, max_length=MAX_EDITS)
    allergens: AdaptationAllergens = Field(default_factory=list, description="User's allergens; a swap that adds one is reported, not blocked.")
    diet: Literal["vegan", "vegetarian", "pescatarian"] | None = Field(None, description="User's diet; a swap that breaks it is reported.")


class SuggestionsRequest(BaseModel):
    region: Region = Field(..., description="Nutrition region: IE / HU / EU / SI.")
    mode: Mode = Field(
        "nutrition",
        description="Optimisation target: 'nutrition' (swap to improve Nutri-Score), "
                    "'sustainability' (swap to cut CO2e), 'cost' (swap to a cheaper "
                    "same-category substitute), or 'reduce_quantity' (use less of "
                    "the worst nutrient contributor when no swap helps), or 'vegan' "
                    "(replace a known vegan-blocking ingredient with an explicitly "
                    "vegan-suitable candidate), or 'vegetarian' (the same "
                    "evidence-backed flow for vegetarian suitability). Vegan and "
                    "vegetarian are the currently supported consumer groups and use "
                    "FATO-aligned Neo4j suitability evidence.",
    )
    max_swaps: int = Field(
        1,
        ge=1,
        le=3,
        description="Number of top-ranked substitute suggestions to return (after LLM filter, if enabled).",
    )
    use_llm: bool = Field(
        False,
        description="If true, run an LLM judge over the deterministic candidate set to drop "
                    "culinary-nonsense swaps and rerank by recipe-aware sense. The judge cannot "
                    "invent substitutes; on any failure the deterministic ranking is returned.",
    )
    goal_nutrients: List[str] = Field(
        default_factory=list,
        description="Member dietary goals biasing which Nutri-Score nutrient is targeted "
                    "(nutrition mode only). Accepts goal slugs (reduce_fat, reduce_sugar, "
                    "reduce_salt, reduce_calories) or nutrient keys (saturated_fats, sugar, "
                    "sodium, energy). A goal wins only if the recipe actually scores badly on it.",
    )
    target_serves: Optional[float] = Field(
        None,
        gt=0,
        description="Required for portion mode: scale the profiled ingredient weights to this serving count.",
    )


class Explanation(BaseModel):
    headline: str
    reason: str
    warning: Optional[str] = None


class Suggestion(BaseModel):
    rank: int
    action: Literal["swap", "reduce", "scale"] = Field(
        "swap",
        description="'swap' replaces the ingredient with a substitute; 'reduce' keeps the "
                    "ingredient but uses less of it (reduce_quantity mode).",
    )
    original_ingredient: str = Field(
        ...,
        description="The ingredient being replaced or reduced (same across all suggestions in a single response).",
    )
    # Swap-only fields (null for action='reduce').
    substitute_name: Optional[str] = None
    source: Optional[Literal["miskg", "foodon", "elastic"]] = None
    category_distance: Optional[Literal["low", "medium", "high"]] = None
    flavor_similarity: Optional[float] = Field(
        None,
        description="FlavorDB flavor-compound Jaccard between original and substitute, in [0,1]. "
                    "Used only as a tiebreak among culinarily-sane candidates; null when either "
                    "ingredient's FlavorDB coverage is too sparse to trust.",
    )
    introduces_allergen: bool = False
    new_allergens: list[str] = Field(default_factory=list)
    explanation: Explanation
    llm_justification: Optional[str] = Field(
        None,
        description="LLM-generated recipe-aware rationale. Present only when use_llm=true and "
                    "the judge accepted this candidate; null otherwise.",
    )
    suitability_status: Optional[
        Literal["suitable", "not_suitable", "unknown"]
    ] = None
    suitability_reasons: list[str] = Field(default_factory=list)
    suitability_classification_version: Optional[str] = None
    simulated_consumer_status: Optional[
        Literal["suitable", "not_suitable", "unknown"]
    ] = None
    nutrition_match: Optional[dict[str, Any]] = None
    adapted_recipe: Optional[dict[str, Any]] = None

    # ---- reduce_quantity-mode metrics (populated when action='reduce') ----
    reduced_from_weight_g: Optional[float] = None
    reduced_to_weight_g: Optional[float] = None
    reduction_pct: Optional[float] = Field(
        None, description="Fraction of the original weight removed (0.5 = halved)."
    )

    # ---- nutrition-mode metrics (populated when mode=nutrition) ----
    simulated_nutri_score: Optional[str] = None
    nutri_score_points_saved: Optional[int] = None
    relative_improvement: Optional[float] = None
    target_nutrient_per_100g: Optional[float] = None
    original_per_100g: Optional[float] = None
    nutrient_delta_per_serving: Optional[dict[str, float]] = None

    # ---- sustainability-mode metrics (populated when mode=sustainability) ----
    simulated_co2e_per_serving_kg: Optional[float] = None
    co2e_reduction_per_serving_kg: Optional[float] = None
    co2e_reduction_pct: Optional[float] = None
    original_cf_kg_co2e_per_kg: Optional[float] = Field(
        None,
        description="Carbon footprint of the original ingredient (kg CO2e / kg).",
    )
    candidate_cf_kg_co2e_per_kg: Optional[float] = Field(
        None,
        description="Carbon footprint of the substitute (kg CO2e / kg).",
    )
    adjusted_serves: Optional[float] = None
    scale_factor: Optional[float] = None

    # ---- cost-mode metrics (populated when mode=cost) ----
    food_category: Optional[str] = Field(
        None,
        description="Cost catalogue food_category shared by the original ingredient and "
                    "this substitute (e.g. 'meat', 'dairy and eggs').",
    )
    simulated_cost_per_serving_eur: Optional[float] = None
    cost_reduction_per_serving_eur: Optional[float] = None
    cost_reduction_pct: Optional[float] = None
    original_price_eur_kg: Optional[float] = Field(
        None, description="Price of the original ingredient (EUR / kg) in the requested region."
    )
    candidate_price_eur_kg: Optional[float] = Field(
        None, description="Price of the substitute (EUR / kg) in the requested region."
    )


class LLMRejection(BaseModel):
    substitute_name: str
    reason: Optional[str] = None


class SuggestionsResponse(BaseModel):
    recipe_id: str
    region: Region
    mode: Mode = Field(..., description="Which optimisation target produced this response.")

    # ---- always-populated context ----
    status: Literal["ok", "already_optimal", "no_suggestions"] = Field(
        "ok",
        description="'already_optimal': nothing to adapt (recipe scores below the target "
                    "threshold everywhere). 'no_suggestions': a target exists but no viable "
                    "swap/reduction was found. Both are successful outcomes with empty "
                    "suggestions, not errors.",
    )
    message: Optional[str] = Field(
        None,
        description="Human-readable note accompanying non-'ok' statuses.",
    )
    offending_ingredient: str = ""
    offending_ingredient_contribution_pct: float = Field(
        0.0,
        description="Share of the target metric attributable to the offending ingredient. "
                    "Nutrition mode: % of recipe's target-nutrient total. "
                    "Sustainability mode: % of recipe's total CO2e.",
    )

    # ---- nutrition-mode context (populated when mode=nutrition) ----
    current_nutri_score: Optional[str] = None
    target_nutrient: Optional[str] = None
    target_nutrient_label: Optional[str] = None
    target_nutrient_points: Optional[int] = None
    target_nutrient_points_max: Optional[int] = None

    # ---- sustainability-mode context (populated when mode=sustainability) ----
    current_co2e_per_serving_kg: Optional[float] = None
    current_co2e_total_kg: Optional[float] = None

    # ---- cost-mode context (populated when mode=cost) ----
    current_cost_per_serving_eur: Optional[float] = None
    current_cost_total_eur: Optional[float] = None
    unpriced_ingredients: list[str] = Field(
        default_factory=list,
        description="Ingredients excluded from the cost total because they didn't "
                    "resolve in the cost catalogue for this region.",
    )

    # ---- consumer-group adaptation context (vegan/vegetarian modes) ----
    target_consumer_group: Optional[Literal["vegan", "vegetarian"]] = None
    current_consumer_status: Optional[
        Literal["suitable", "not_suitable", "unknown"]
    ] = None
    blocking_ingredients: list[str] = Field(default_factory=list)
    unknown_ingredients: list[str] = Field(default_factory=list)

    suggestions: list[Suggestion]

    # ---- LLM metadata (populated when use_llm=true) ----
    llm_used: bool = Field(False, description="Whether the LLM judge ran and produced this ranking.")
    llm_model: Optional[str] = Field(None, description="Model id that produced the ranking (e.g. 'qwen3-32b').")
    llm_source: Optional[Literal["vllm", "groq", "openrouter"]] = None
    llm_rejected: list[LLMRejection] = Field(
        default_factory=list,
        description="Candidates the LLM dropped as culinary-nonsense, with reasons.",
    )


class SwapInput(BaseModel):
    original_ingredient: str
    substitute_ingredient: str
    weight_g: Optional[float] = Field(
        None,
        gt=0,
        description="Override for the substitute weight. Defaults to the original ingredient's weight.",
    )


class SimulateRequest(BaseModel):
    region: Region
    swap: SwapInput


class NutrientDelta(BaseModel):
    per_serving: dict[str, float]
    per_100g: dict[str, float]


class SimulateResponse(BaseModel):
    recipe_id: str
    region: Region
    original_nutri_score: str
    simulated_nutri_score: str
    nutri_score_points_delta: int
    original_total_nutrients_per_100g: dict[str, float]
    simulated_total_nutrients_per_100g: dict[str, float]
    original_total_nutrients_per_serving: dict[str, float]
    simulated_total_nutrients_per_serving: dict[str, float]
    nutrient_delta: NutrientDelta
    simulated_nutri_score_breakdown: dict[str, Any]
    original_co2e_per_serving_kg: Optional[float] = None
    simulated_co2e_per_serving_kg: Optional[float] = None
    co2e_reduction_per_serving_kg: Optional[float] = None


class AdaptationResponse(BaseModel):
    """One answer shape for every mode (a recipe_adaptations row). `adapted`, `original`, `swap` and `benefit` are filled when status is `adapted`;
    otherwise `reason_code` and `reason` say why. `status` is `pending` while the live engine runs in the background for a recipe with no
    stored row — poll again. `offending` and `applied_restrictions` appear when the user sent allergens or a diet. When the requested region
    has no stored row, the answer is the recipe's home-region row: `region` is that home region and `region_fallback`/`requested_region` say so."""

    model_config = ConfigDict(extra="allow")
    recipe_id: str
    mode: AdaptMode
    goals: list[Goal] | None = Field(None, description="The goals of the request, when it sent them.")
    region: Region
    version: str
    status: Literal["adapted", "no_suggestion", "not_scored", "not_suitable_for_user", "pending"]
    is_adapted: bool
    reason_code: str | None = None
    reason: str | None = None
    requested_region: Optional[Region] = Field(None, description="The region the caller asked for, when it differs from `region`.")
    region_fallback: bool = Field(False, description="True when `region` had no stored row and the answer is the recipe's home-region row.")
    original: dict | None = None
    adapted: dict | None = None
    swap: dict | list | None = None
    benefit: dict | None = None
    provenance: dict | None = None
    nutrients_per_serving: dict | None = Field(None, description="{before, after} of the adapted recipe; null when it cannot be recalculated.")
    nutri_score: dict | None = Field(None, description="{before, after} letters; after is null when a food is only added beside the recipe.")
    serve_with: dict | None = Field(None, description="{food, grams_per_serving, gap, explanation, note}: the recipe is unchanged and this food "
                                    "adds what it lacks (fibre, protein or fruit and vegetables); status is no_suggestion, reason_code serve_with.")
    alternatives: list[dict] | None = Field(None, description="Similar recipes that do better on the goal, each with its nutrients_per_serving: "
                                            "when there is no usable swap.")
