"""FastAPI router for the adaptation service.

Mounted by the main API (`recipe_wrangler.api.main`) and by `app.py` for
standalone development runs.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Path, Query

from .schemas import (
    AdaptationResponse,
    SimulateRequest,
    SimulateResponse,
    SuggestionsRequest,
    SuggestionsResponse,
    EnhancementRequest,
    SmallGainRequest,
)
from .service import generate_suggestions, simulate_swap
from .enhancement_response import EnhancementResponse


router = APIRouter(prefix="/api/v1/recipes", tags=["adaptation"])


@router.get("/{recipe_id}/adaptations", response_model=AdaptationResponse)
def stored_adaptation(
    recipe_id: str = Path(..., description="Recipe ID as stored in PostgreSQL profile."),
    mode: Literal["sustainability", "nutrition", "combined"] = Query("sustainability"),
    region: Literal["IE", "HU", "SI", "EU"] = Query(..., description="Region of the adaptation."),
    allergens: list[str] = Query([], description="User's allergens; no swap may contain them."),
    diet: Literal["vegan", "vegetarian", "pescatarian"] | None = Query(None, description="User's diet; no swap may break it."),
    cost: Literal["any", "same", "cheaper"] = Query("any", description="Cost limit per serving: 'same' allows a swap up to EUR 0.10 dearer, 'cheaper' needs one at least EUR 0.05 cheaper. Similar recipes are filtered by cost category."),
    time: Literal["any", "same", "faster"] = Query("any", description="Cooking time: 'same' drops swaps that cook longer, 'faster' swaps dried pulses for tinned or lists quicker recipes."),
    background_tasks: BackgroundTasks = None,
) -> dict:
    """The adaptation of a recipe for one mode and region, in the same shape for every mode: the stored row, or the home-region stored row
    marked with that region when this region has none. A recipe with no stored row at all answers `pending` and runs the engine in the
    background — poll again for the result. Restricted requests on a recomputing mode still run the engine; restricted nutrition checks
    the stored swap. With no usable swap, `alternatives` lists similar recipes that do better on the mode's goal under the same options."""
    from .adaptation_row import adaptation_row
    row = adaptation_row(recipe_id, mode, region, allergens, diet, background=background_tasks.add_task if background_tasks else None,
                         cost=cost, time=time)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No {mode} adaptation for recipe {recipe_id} in region {region}.")
    return row


@router.post("/{recipe_id}/adapt/enhance", response_model=EnhancementResponse)
def enhance(payload: EnhancementRequest, recipe_id: str = Path(...)) -> dict:
    """Run controlled adaptation; return an unsaved draft or explicit evidence gaps."""
    from .enhancement_pipeline import enhance_active_recipe
    from .service import _region_to_source
    return enhance_active_recipe(recipe_id, _region_to_source(payload.region), mode=payload.mode,
        goal_nutrients=payload.goal_nutrients, constraints=payload.constraints, cost_country=payload.region)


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
) -> SuggestionsResponse:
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
