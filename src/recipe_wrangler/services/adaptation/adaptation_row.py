"""One answer shape for every adaptation mode: a `recipe_adaptations`-shaped row.
Stored row first; when the requested region has no stored row, the row stored in the recipe's home region answers at once, marked with that
region (`region` stays the row's own, `requested_region`/`region_fallback` say a fallback happened). A recipe with no stored row at all runs
that mode's engine in the background when the caller passes a scheduler and answers `pending` until the run lands; without a scheduler the
engine runs inline. Only the engines differ per mode, the request and the row are the same."""
from __future__ import annotations

import threading

from .nutrition_reasons import WHY as NUTRITION_WHY
from .sustainability_reasons import WHY as SUSTAINABILITY_WHY
from .cost_reasons import WHY as COST_WHY
from .time_reasons import WHY as TIME_WHY

PENDING = 'pending'
PENDING_REASON = 'No stored adaptation yet; the live engine is running in the background. Poll this endpoint again.'

# (recipe_id, mode, region, allergens, diet) -> live-engine row, or None while the background run is in flight
_background_runs: dict[tuple, dict | None] = {}
_background_lock = threading.Lock()


def _nutrition_live(recipe_id, region, allergens, diet):
    from .nutrition_adaptation import adapt_active_recipe, live_row
    from .service import _region_to_source
    return live_row(adapt_active_recipe(recipe_id, _region_to_source(region), allergens=allergens, diet=diet), region)


def _cost_live(recipe_id, region, allergens, diet):
    from .cost_live import adapt_active_recipe
    from .cost_llm import client
    return adapt_active_recipe(recipe_id, region, allergens=allergens, diet=diet, llm=client())


def _time_live(recipe_id, region, allergens, diet):
    from .cost_llm import client
    from .time_live import adapt_active_recipe
    return adapt_active_recipe(recipe_id, region, allergens=allergens, diet=diet, llm=client('TIME_ADAPT_LLM'))


def _sustainability_live(recipe_id, region, allergens, diet):
    from .sustainability_live import adapt_active_recipe
    return adapt_active_recipe(recipe_id, region, allergens=allergens, diet=diet)


# live engine, whether a restricted request recomputes instead of checking the stored swap, reason sentences
# ponytail: nutrition live takes minutes, so restricted nutrition checks the stored swap
MODES = {
    'nutrition': (_nutrition_live, False, NUTRITION_WHY),
    'sustainability': (_sustainability_live, True, SUSTAINABILITY_WHY),
    'cost': (_cost_live, True, COST_WHY),
    'time': (_time_live, True, TIME_WHY),
}


def _run_live_and_remember(recipe_id, mode, region, allergens, diet):
    """Background task: run the mode's engine once and remember the row, so the next poll serves it."""
    live = MODES[mode][0]
    try:
        row = live(recipe_id, region, allergens, diet)
        if row.get('status') == 'failed':  # never answer from a run the engine could not complete
            row = dict(row, status='not_scored', is_adapted=False)
    except Exception as exc:  # a background task must never take the worker down
        row = dict(recipe_id=recipe_id, mode=mode, region=region, version='live', status='not_scored', is_adapted=False,
                   reason_code='not_scored', original=None, adapted=None, swap=None, benefit=None,
                   provenance={'source': 'live', 'reason': f'engine_error: {exc}'})
    with _background_lock:
        _background_runs[(recipe_id, mode, str(region).upper(), tuple(allergens), diet)] = row


def _pending_row(recipe_id, mode, region):
    return dict(recipe_id=recipe_id, mode=mode, region=region, version='live', status=PENDING, is_adapted=False,
                reason_code=PENDING, reason=PENDING_REASON, original=None, adapted=None, swap=None, benefit=None,
                provenance={'source': 'live'})


def adaptation_row(recipe_id, mode, region, allergens=(), diet=None, background=None):
    """The adaptation row for one recipe, mode and region, or None when nothing is stored and the mode has no engine.
    `background` is a task scheduler (FastAPI's BackgroundTasks.add_task): with it, a recipe with no stored row answers `pending`
    and the engine runs after the response; without it, the engine runs inline."""
    from recipe_wrangler.repositories.recipe_adaptations import get_adaptation, get_any_adaptation
    from .nutrition_adaptation import restrict_stored_row
    live, recompute_when_restricted, why = MODES[mode]
    restricted = bool(allergens or diet)
    region = str(region).upper()
    row = get_adaptation(recipe_id, mode, region)
    if row is None:  # the requested region has no stored row: answer from the home-region row, marked with that region
        fallback = get_any_adaptation(recipe_id, mode)
        if fallback is not None:
            row = dict(fallback, requested_region=region, region_fallback=True)
    if live and (row is None or (restricted and recompute_when_restricted)):
        if row is None and background is not None:
            key = (recipe_id, mode, region, tuple(allergens), diet)
            with _background_lock:
                state = _background_runs.get(key, 'absent')
                if state == 'absent':
                    _background_runs[key] = None  # claim the run so concurrent requests do not schedule it twice
                    claimed = True
                else:
                    claimed = False
            if claimed:
                background(_run_live_and_remember, recipe_id, mode, region, tuple(allergens), diet)
            if isinstance(state, dict):  # a background run already landed: serve it instead of pending
                row = state
            else:
                return _pending_row(recipe_id, mode, region)
        else:
            row = live(recipe_id, region, allergens, diet)
            if row['status'] == 'failed':  # never answer a restricted request from a stored row the engine could not check
                row = dict(row, status='not_scored', is_adapted=False)
    elif row is not None and restricted:
        row = restrict_stored_row(row, allergens, diet)
    if row is not None and row['status'] != 'adapted':
        row['reason'] = why.get(row['reason_code']) or (row.get('provenance') or {}).get('reason')
    return row
