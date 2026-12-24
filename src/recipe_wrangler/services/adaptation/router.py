"""FastAPI router for the adaptation service.

Mounted by the main API (`recipe_wrangler.api.main`) and by `app.py` for
standalone development runs.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from recipe_wrangler.api.guards import charge_model_calls
from recipe_wrangler.api.identity import Caller, get_caller

from .schemas import (
    adaptation_allergens,
    AdaptationResponse,
    AdaptMode,
    AnalysedRecipeRequest,
    SimulateRequest,
    SimulateResponse,
    SuggestionsRequest,
    SuggestionsResponse,
    EnhancementRequest,
    Goal,
    SimulationRequest,
    SmallGainRequest,
    resolve_goals,
)
from .service import generate_suggestions, simulate_swap
from .enhancement_response import EnhancementResponse


router = APIRouter(prefix="/api/v1/recipes", tags=["adaptation"])


@router.get("/{recipe_id}/adaptations", response_model=AdaptationResponse)
def stored_adaptation(
    recipe_id: str = Path(..., description="Recipe ID as stored in PostgreSQL profile."),
    mode: Annotated[AdaptMode | None, Query(description="Default `sustainability`. Not with `goals`.")] = None,
    region: Literal["IE", "HU", "SI", "EU"] = Query(..., description="Region of the adaptation."),
    allergens: list[str] = Query([], description="User's allergens; no swap may contain them."),
    diet: Literal["vegan", "vegetarian", "pescatarian"] | None = Query(None, description="User's diet; no swap may break it."),
    cost: Literal["any", "same", "cheaper"] = Query("any", description="Cost limit per serving: 'same' allows a swap up to EUR 0.10 dearer, 'cheaper' needs one at least EUR 0.05 cheaper. Similar recipes are filtered by cost category."),
    time: Literal["any", "same", "faster"] = Query("any", description="Cooking time: 'same' drops swaps that cook longer, 'faster' swaps dried pulses for tinned or lists quicker recipes."),
    goals: Annotated[list[Goal] | None, Query(description="What the user wants: nutrition, sustainability and/or cost (cheaper); repeat the parameter. Replaces `mode`. With cost, the swap is cheaper and a goal left out (nutrition or CO2e) does not get worse.")] = None,
) -> dict:
    """The adaptation of a recipe for one mode and region, in the same shape for every mode: the stored row, or the home-region stored row
    marked with that region when this region has none. A request the engine must answer waits up to ADAPT_LIVE_WAIT_S (default 8 s) for
    it, then answers `pending` while the run goes on (live_jobs) — poll again for the result. Restricted nutrition checks
    the stored swap. With no usable swap, `alternatives` lists similar recipes that do better on the mode's goal under the same options."""
    from .adaptation_row import adaptation_row
    try:
        mode, cost = resolve_goals(goals, mode, cost, "sustainability")
        allergens = adaptation_allergens(allergens)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    row = adaptation_row(recipe_id, mode, region, allergens, diet, background=True,
                         cost=cost, time=time)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No {mode} adaptation for recipe {recipe_id} in region {region}.")
    return dict(row, goals=goals) if goals else row


@router.post("/adapt", response_model=AdaptationResponse)
def adapt_analysed_recipe(payload: AnalysedRecipeRequest, caller: Caller = Depends(get_caller)) -> dict:
    """The adaptation of a recipe we do not store (a user's own), from its /profile response. Same engines and answer shape as
    `GET /{recipe_id}/adaptations`, computed in the request; nothing is saved. With no usable swap, `alternatives` lists similar catalogue recipes.
    409 `profile_outdated`: the food data changed since the analysis, call /profile again."""
    from . import stored_swaps
    from .inline_recipe import AnalysisError, adapt
    if stored_swaps.enabled():  # the hosted swap review may run (up to MAX_REVIEWS calls)
        charge_model_calls(caller, stored_swaps.MAX_REVIEWS, feature="adapt_inline_review")
    try:
        row = adapt(payload)
    except AnalysisError as error:
        raise HTTPException(status_code=409 if error.reason == 'profile_outdated' else 422, detail=error.reason) from error
    return dict(row, goals=payload.goals) if payload.goals else row


@router.post("/{recipe_id}/adapt/enhance", response_model=EnhancementResponse)
def enhance(payload: EnhancementRequest, recipe_id: str = Path(...)) -> dict:
    """Run controlled adaptation; return an unsaved draft or explicit evidence gaps."""
    from .enhancement_pipeline import enhance_active_recipe
    from .service import _region_to_source
    return enhance_active_recipe(recipe_id, _region_to_source(payload.region), mode=payload.mode,
        goal_nutrients=payload.goal_nutrients, constraints=payload.constraints, cost_country=payload.region)


def _simulation(call):
    from .simulate import NotReady, SimulationError
    try:
        return call()
    except SimulationError as error:
        raise HTTPException(status_code=422 if error.reason.startswith('bad_') else 404, detail=error.detail()) from error
    except NotReady as error:
        raise HTTPException(status_code=503, detail=error.detail(),
                            headers={"Retry-After": str(error.retry_after)}) from error


@router.get("/{recipe_id}/simulate")
def simulation_options(recipe_id: str = Path(...), region: Literal["IE", "HU", "SI", "EU"] = Query(...)) -> dict:
    """/simulate start: the recipe's lines (main ingredient first, flags for the line that costs the most Nutri-Score points and the one
    with the most CO2e) and the baseline nutrition and CO2e per serving. Deterministic, no model calls."""
    from .simulate import options
    return _simulation(lambda: options(recipe_id, region))


@router.get("/{recipe_id}/simulate/foods")
def simulation_foods(recipe_id: str = Path(...), region: Literal["IE", "HU", "SI", "EU"] = Query(...),
                     position: int = Query(..., ge=0, le=10_000), q: str = Query("", max_length=100),
                     limit: int = Query(30, ge=1, le=100),
                     allergens: list[str] = Query([], description="User's allergens; foods with them are left out."),
                     diet: Literal["vegan", "vegetarian", "pescatarian"] | None = Query(None)) -> dict:
    """Foods that may replace the line at `position`, filtered by the words of `q`.

    503 with Retry-After while the swap foods are still loading after a start
    (the recipe-usage count reads every stored profile run): a request never
    waits on that load."""
    from .simulate import foods
    try:
        allergens = adaptation_allergens(allergens)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _simulation(lambda: foods(recipe_id, region, position, q, limit, allergens, diet))


@router.post("/{recipe_id}/simulate")
def simulation(payload: SimulationRequest, recipe_id: str = Path(...)) -> dict:
    """The user's own edits (swap, grams, remove): nutrition and CO2e per serving before and after, a cost verdict on the edited lines
    (cheaper, same, dearer; null without prices) and allergen or diet warnings. Not a recommendation."""
    from .simulate import simulate
    return _simulation(lambda: simulate(recipe_id, payload.region, [e.model_dump() for e in payload.edits], payload.allergens, payload.diet))


@router.post("/{recipe_id}/simulate/recipe")
def simulation_recipe(payload: SimulationRequest, recipe_id: str = Path(...),
                      caller: Caller = Depends(get_caller)) -> dict:
    """"Show full recipe" after the user's edits: title, ingredient lines (`changed_lines` marks the edited ones), steps and the recipe's
    time in minutes. The steps are rewritten live by a hosted model when they name a changed food (`steps_rewritten` true); otherwise,
    or when the model is off, unavailable or its answer fails the checks, they are the original steps and `steps_reason` says why."""
    from .simulate import _model, full_recipe
    if payload.edits and _model() is not None:  # a hosted step rewrite may run
        charge_model_calls(caller, 1, feature="simulate_steps")
    return _simulation(lambda: full_recipe(recipe_id, payload.region, [e.model_dump() for e in payload.edits]))


def nutrition_adaptation(payload: SmallGainRequest, recipe_id: str = Path(...)) -> dict:
    """Healthier version by amount cuts, curated food swaps and extra vegetables; unsaved, deterministic, no LLM."""
    from .service import _region_to_source
    from .nutrition_adaptation import adapt_active_recipe
    return adapt_active_recipe(recipe_id, _region_to_source(payload.region), allergens=payload.allergens, diet=payload.diet)


@router.post(
    "/{recipe_id}/adapt/suggestions",
    response_model=SuggestionsResponse,
)
def suggestions(
    payload: SuggestionsRequest,
    recipe_id: str = Path(..., description="Recipe ID as stored in PostgreSQL profile."),
    caller: Caller = Depends(get_caller),
) -> SuggestionsResponse:
    if payload.use_llm:
        charge_model_calls(caller, 1, feature="adapt_suggestions_judge")
    result = generate_suggestions(
        recipe_id=recipe_id,
        region=payload.region,
        max_swaps=payload.max_swaps,
        use_llm=payload.use_llm,
        mode=payload.mode,
        goal_nutrients=payload.goal_nutrients,
        target_serves=payload.target_serves,
    )
    return SuggestionsResponse(**result)


@router.post(
    "/{recipe_id}/adapt/simulate",
    response_model=SimulateResponse,
)
def simulate(
    payload: SimulateRequest,
    recipe_id: str = Path(..., description="Recipe ID as stored in PostgreSQL profile."),
) -> SimulateResponse:
    result = simulate_swap(
        recipe_id=recipe_id,
        region=payload.region,
        original_ingredient=payload.swap.original_ingredient,
        substitute_ingredient=payload.swap.substitute_ingredient,
        weight_g=payload.swap.weight_g,
    )
    return SimulateResponse(**result)
