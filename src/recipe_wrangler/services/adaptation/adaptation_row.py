"""One answer shape for every adaptation mode: a `recipe_adaptations`-shaped row.
Stored row first; when the requested region has no stored row, the row stored in the recipe's home region answers at once, marked with that
region (`region` stays the row's own, `requested_region`/`region_fallback` say a fallback happened). A recipe with no stored row at all runs
that mode's engine off the request thread (live_jobs: bounded per-mode pools, one run per key, finished rows kept for a while) when the
caller allows a `pending` answer, and answers `pending` until the run lands; without that the engine runs inline (the precompute scripts). Only the engines differ per mode, the request and the row are the same."""
from __future__ import annotations

import copy
import logging
from functools import lru_cache

from recipe_wrangler.tools import es_recipe_search as es

from .combined import KEEP
from .combined_live import KEEP_WHY
from .combined_live import WHY as COMBINED_WHY
from .nutrition_reasons import WHY as NUTRITION_WHY
from .sustainability_reasons import WHY as SUSTAINABILITY_WHY
from . import live_jobs

logger = logging.getLogger(__name__)

PENDING = 'pending'
RETRY_AFTER_SECONDS = 10  # live engines take 5 to 60 s; the client polls again after this
CHANGES_COST_REASON = 'The swap would make the recipe more expensive, so it is not suggested.'
UNKNOWN_COST_REASON = 'The cost of the swap cannot be checked, so it is not suggested.'
NOT_CHEAPER_REASON = 'The swap does not make the recipe cheaper, so it is not suggested.'
TAKES_LONGER_REASON = 'The swap would make the recipe take longer to cook, so it is not suggested.'
NO_FASTER_REASON = 'No ingredient change makes this recipe faster.'
ALREADY_LOWEST_REASON = 'This recipe is already in the lowest cost category, so nothing is cheaper.'
# swap cost checks each cost option accepts
COST_ACCEPTS = {'same': ('same', 'lower'), 'cheaper': ('lower',)}
ALTERNATIVES_REASON = {'serve_with': 'The recipe is unchanged; this food adds what it lacks. You might also like these.',
                       'already_healthy': 'Already a healthy choice. You might also like these.',
                       'better_on_both': 'No swap improves both the Nutri-Score and the carbon footprint, but these similar recipes do.',
                       'healthier_alternatives': 'Healthier alternatives to this recipe.'}
ALREADY_A_REASON = 'This recipe already scores Nutri-Score A, and no swap or similar recipe also lowers its carbon footprint.'
PENDING_REASON = 'No stored adaptation yet; the live engine is running in the background. Poll this endpoint again.'
ENGINE_ERROR_REASON = 'This adaptation could not be worked out right now. Please try again later.'


def _nutrition_live(recipe_id, region, allergens, diet):
    from .nutrition_adaptation import adapt_active_recipe, live_row
    from .service import _region_to_source
    return live_row(adapt_active_recipe(recipe_id, _region_to_source(region), allergens=allergens, diet=diet), region)


def _sustainability_live(recipe_id, region, allergens, diet):
    from .sustainability_live import adapt_active_recipe
    return adapt_active_recipe(recipe_id, region, allergens=allergens, diet=diet)


def _combined_live(recipe_id, region, allergens, diet):
    from .combined_live import adapt_active_recipe
    return adapt_active_recipe(recipe_id, region, allergens=allergens, diet=diet)


def _cheaper_live(mode):
    def live(recipe_id, region, allergens, diet):
        from .combined_live import adapt_cheaper
        return adapt_cheaper(recipe_id, region, allergens=allergens, diet=diet, mode=mode)
    return live


# live engine, whether a restricted request recomputes instead of checking the stored swap, reason sentences
# ponytail: nutrition live takes minutes, so restricted nutrition checks the stored swap
MODES = {
    'nutrition': (_nutrition_live, False, NUTRITION_WHY),
    'sustainability': (_sustainability_live, True, SUSTAINABILITY_WHY),
    'combined': (_combined_live, True, COMBINED_WHY),
    **{mode: (_cheaper_live(mode), True, KEEP_WHY[mode]) for mode in KEEP},
}


def _engine_failed_row(recipe_id, mode, region):
    """The answer when the engine raised: a fixed sentence (never the exception text), and nothing is kept, so the next request retries."""
    return dict(recipe_id=recipe_id, mode=mode, region=region, version='live', status='not_scored', is_adapted=False,
                reason_code='engine_error', reason=ENGINE_ERROR_REASON, original=None, adapted=None, swap=None, benefit=None,
                provenance={'source': 'live'})


def _pending_row(recipe_id, mode, region):
    return dict(recipe_id=recipe_id, mode=mode, region=region, version='live', status=PENDING, is_adapted=False,
                reason_code=PENDING, reason=PENDING_REASON, retry_after_seconds=RETRY_AFTER_SECONDS, original=None, adapted=None, swap=None, benefit=None,
                provenance={'source': 'live'})


def adaptation_row(recipe_id, mode, region, allergens=(), diet=None, background=None, cost='any', time='any'):
    """A request without allergens or diet is answered from the stored answer for its cost and time option when there is one
    (scripts/adaptation/precompute_answers.py and precompute_options.py write them with `compute_adaptation_row`); every other request,
    and a recipe without a stored answer, is computed."""
    if mode in KEEP:
        cost = 'cheaper'  # these modes are always the cheaper option
    if not (allergens or diet):
        from recipe_wrangler.repositories.recipe_adaptations import get_answer, get_option
        if cost == time == 'any':
            answer = get_answer(recipe_id, mode, str(region).upper())
        else:
            answer = get_option(recipe_id, mode, str(region).upper(), f'{cost}:{time}')
        if answer:
            return answer
    return compute_adaptation_row(recipe_id, mode, region, allergens, diet, background, cost, time)


def compute_adaptation_row(recipe_id, mode, region, allergens=(), diet=None, background=None, cost='any', time='any', search=False):
    """The adaptation row under the user's options. With `time='same'` a swap that cooks longer is not offered; with `time='faster'` the only swap
    is dried pulses to tinned, in nutrition mode. With `cost='same'` it is offered only when it is known
    not to cost noticeably more per serving; with `cost='cheaper'` only when it is known to save visibly.
    Without a usable swap, `alternatives` lists similar recipes under the same options. An answer that only adds a food beside the recipe
    is replaced by them when there are any.
    `search=True` (the precompute; too slow for a request): when the stored swap does not fit the options, the engine looks for one that does."""
    from . import fallback, time_swap
    if mode in KEEP:
        cost = 'cheaper'
    if time == 'faster':
        row = _faster_row(recipe_id, mode, str(region).upper(), allergens, diet)
    else:
        row = _swap_row(recipe_id, mode, region, allergens, diet, background, cost, time)
    if row is None or row['status'] == PENDING:
        return row
    # only where there is a swap to replace: a fresh search never adds one the default answer lacks
    if search and time != 'faster' and not (allergens or diet) and row['status'] == 'adapted' and not _addition_only(row) \
            and not _fits(recipe_id, row, cost, time):
        found = _search_swap(recipe_id, mode, str(region).upper(), cost, time == 'same')
        if found['status'] == 'adapted' and not _addition_only(found):
            row = found
    if time == 'same' and row['status'] == 'adapted' and time_swap.takes_longer(row.get('swap')):
        row = dict(row, status='no_suggestion', is_adapted=False, adapted=None, swap=None, benefit=None,
                   reason_code='takes_longer', reason=TAKES_LONGER_REASON)
    if row['status'] == 'adapted' and cost != 'any':
        try:
            check = fallback.swap_cost_check(recipe_id, row)
        except Exception:  # an unpriceable swap is reported as unknown, never as checked
            logger.exception('swap cost check failed for %s', recipe_id)
            check = 'unknown'
        row = dict(row, cost_check=check)
        if check not in COST_ACCEPTS[cost]:
            code, reason = {'changed': ('changes_cost_category', CHANGES_COST_REASON), 'unknown': ('cost_unknown', UNKNOWN_COST_REASON),
                            'same': ('not_cheaper', NOT_CHEAPER_REASON)}[check]
            row.update(status='no_suggestion', is_adapted=False, adapted=None, swap=None, benefit=None,
                       reason_code=code, reason=reason)
    if row['status'] == 'adapted' and time == 'faster':
        return row  # no recalculated nutrients: the same pulses, bought cooked
    if row['status'] == 'adapted' and not _addition_only(row) and not _one_goal(row):
        return _with_nutrients(row)
    try:
        doc = fallback.recipe_doc(recipe_id)
        if doc is not None:
            row['alternatives'] = fallback.similar_recipes(recipe_id, doc, mode, region, allergens, diet, cost, time)
            if mode == 'combined' and row['status'] != 'adapted' and not row['alternatives'] and doc.get(f'nutri_score_{es._resolve_region(region)}') == 'A':
                row.update(reason_code='already_healthy', reason=ALREADY_A_REASON)
            if cost == 'cheaper' and row['status'] == 'no_suggestion' and not row['alternatives'] and doc.get('cost_category') == 'low':
                row.update(reason_code='already_lowest_cost', reason=ALREADY_LOWEST_REASON)
    except Exception:  # the search index being down must not lose the answer
        logger.exception('similar recipes unavailable for %s', recipe_id)
    if row['status'] != 'adapted':
        return row
    return _alternatives_instead(row) if row.get('alternatives') else _with_nutrients(row)  # "serve with" only when nothing else


def _fits(recipe_id, row, cost, time):
    from . import fallback, time_swap
    if time == 'same' and time_swap.takes_longer(row.get('swap')):
        return False
    return cost == 'any' or fallback.swap_cost_check(recipe_id, row) in COST_ACCEPTS[cost]


@lru_cache(maxsize=64)
def _search_swap_cached(recipe_id, mode, region, cost, no_slower):
    from . import fallback, time_swap
    priced = fallback.price_filter(recipe_id, region, cost) if cost != 'any' else None

    def price_ok(changes):  # the hook every engine applies before it picks a candidate; it carries the time limit too
        return not (no_slower and time_swap.takes_longer(changes)) and (priced is None or priced(changes))

    if mode == 'nutrition':
        from .nutrition_adaptation import adapt_active_recipe, live_row
        from .service import _region_to_source
        return live_row(adapt_active_recipe(recipe_id, _region_to_source(region), price_ok=price_ok), region)
    from . import combined_live, sustainability_live
    if mode in KEEP:
        return combined_live.adapt_cheaper(recipe_id, region, price_ok=price_ok, mode=mode)
    engine = combined_live if mode == 'combined' else sustainability_live
    return engine.adapt_active_recipe(recipe_id, region, price_ok=price_ok)


def _search_swap(recipe_id, mode, region, cost, no_slower):
    row = copy.deepcopy(_search_swap_cached(recipe_id, mode, region, cost, no_slower))
    row['provenance'] = dict(row.get('provenance') or {}, needs_step_review=True)  # code wrote the lines; the steps are still the old ones
    return row


def _faster_row(recipe_id, mode, region, allergens, diet):
    from . import time_swap
    try:
        # dried to tinned saves time but lowers no footprint, so only nutrition offers it (owner, 10 Dec)
        row = time_swap.faster_row(recipe_id, mode, region, allergens, diet) if mode == 'nutrition' else None
    except Exception:  # without the swap the user still gets quicker recipes
        logger.exception('faster swap unavailable for %s', recipe_id)
        row = None
    return row or dict(recipe_id=recipe_id, mode=mode, region=region, version='live', source='live', status='no_suggestion', is_adapted=False,
                       reason_code='no_faster_swap', reason=NO_FASTER_REASON, original=None, adapted=None, swap=None, benefit=None,
                       provenance={'source': 'live'})


def _with_nutrients(row):
    try:
        from .nutrients import row_nutrients
        return dict(row, **row_nutrients(row))
    except Exception:  # an answer without recalculated nutrients is still an answer
        logger.exception('nutrients unavailable for %s', row.get('recipe_id'))
        return row


def _alternatives_instead(row):
    """An added side leaves the recipe as it was, so the recipe is not adapted: `serve_with` says what to serve with it and why, and similar
    recipes stay beside it. Without a stored addition (an old row) only the wording of the similar recipes applies."""
    healthy = str((row.get('provenance') or {}).get('grade_before')).endswith('A')
    code = 'already_healthy' if healthy else 'healthier_alternatives'
    if _one_goal(row):  # a swap that fixes one goal only gives way to similar recipes that improve both
        code = 'better_on_both'
    serve = _serve_with(row)
    if serve:
        code = 'serve_with'
    row = dict(row, status='no_suggestion', is_adapted=False, original=None, adapted=None, swap=None, benefit=None,
               reason_code=code, reason=ALTERNATIVES_REASON[code], **({'serve_with': serve} if serve else {}))
    row.pop('cost_check', None)
    return row


def _serve_with(row):
    """The added food of an addition-only row, with the sentence code wrote for it (what it adds, which gap it fills)."""
    changes = row.get('swap') or []
    change = next((c for c in ([changes] if isinstance(changes, dict) else changes) if 'addition' in c or str(c.get('category')).startswith('add_')), None)
    if change is None:
        return None
    benefit = row.get('benefit') or {}
    return {'food': change.get('addition') or change.get('candidate_label'), 'grams_per_serving': change.get('grams_per_serving'),
            'gap': str(change.get('category') or '').removeprefix('add_') or None, 'explanation': benefit.get('tip'), 'note': (benefit.get('notes') or [None])[0]}


def _one_goal(row):
    return bool((row.get('benefit') or {}).get('one_goal'))


def _addition_only(row):
    changes = row.get('swap') or []
    changes = [changes] if isinstance(changes, dict) else changes
    return bool(changes) and all('addition' in c or str(c.get('category')).startswith('add_') for c in changes)


def _swap_matches_text(row):
    """Whether a stored nutrition row's `swap` names the lines its text shows as changed. Not so when migration 20261208_0013 ran again over
    rows regenerated after it (restored bundle, 14 Dec): it put the old change back into `swap` and left title, lines and benefit as they were."""
    from .nutrients import matches_text
    changes = row.get('swap') or []
    return matches_text([changes] if isinstance(changes, dict) else changes, row.get('adapted'))


def _swap_row(recipe_id, mode, region, allergens, diet, background, cost='any', time='any'):
    """The adaptation row for one recipe, mode and region, or None when nothing is stored and the mode has no engine.
    `background` truthy (the API route): the engine runs through live_jobs and the answer is `pending` while it is still going after
    ADAPT_LIVE_WAIT_S; falsy (scripts): the engine runs inline."""
    from recipe_wrangler.repositories.recipe_adaptations import get_adaptation, get_any_adaptation
    from . import stored_swaps
    from .nutrition_adaptation import restrict_stored_row
    live, recompute_when_restricted, why = MODES[mode]
    restricted = bool(allergens or diet)
    region = str(region).upper()
    row = get_adaptation(recipe_id, mode, region)
    if row is None:  # the requested region has no stored row: answer from the home-region row, marked with that region
        fallback = get_any_adaptation(recipe_id, mode)
        if fallback is not None:
            row = dict(fallback, requested_region=region, region_fallback=True)
    if mode == 'nutrition' and row is not None and row['status'] == 'adapted' and not _swap_matches_text(row):
        # every later check (allergens, diet, cost, time, nutrients) reads `swap`, so none of them would be about the change the user reads
        row = dict(row, status='not_scored', is_adapted=False, reason_code='stored_swap_mismatch', adapted=None, swap=None, benefit=None)
    if restricted and stored_swaps.enabled() and mode not in KEEP:
        if row is not None and row['status'] == 'adapted':
            checked = restrict_stored_row(row, allergens, diet)  # the reviewed default swap, when it fits everything the user asked
            if checked['status'] == 'adapted' and _fits(recipe_id, checked, cost, time):
                return checked
        picked = stored_swaps.pick(recipe_id, mode, region, allergens, diet, cost, time)
        if picked is not None:  # None: nothing stored for this recipe and region, so answer as without the table
            return picked
    if restricted and recompute_when_restricted and row is not None and row['status'] == 'adapted':
        checked = restrict_stored_row(row, allergens, diet)  # the stored rewrite when it passes; otherwise the engine looks again
        if checked['status'] == 'adapted':
            return checked
    if live and (row is None or (restricted and recompute_when_restricted)):
        if background:
            key = (recipe_id, mode, region, tuple(sorted(set(allergens or ()))), diet)
            try:
                row = live_jobs.run(key, live, recipe_id, region, allergens, diet, lane=mode)
            except Exception:  # not kept by live_jobs: the next request starts a fresh run
                logger.exception('adaptation engine failed for %s %s %s', recipe_id, mode, region)
                return _engine_failed_row(recipe_id, mode, region)
            if row is None:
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
