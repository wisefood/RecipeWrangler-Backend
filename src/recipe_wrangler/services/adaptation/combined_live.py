"""`mode=combined` on one recipe: one change set that improves Nutri-Score and CO2e together, from the candidates of both engines."""
from __future__ import annotations

from . import nutrition_adaptation as na
from . import sustainability_adaptation as sa
from . import sustainability_live as sl
from .combined import substitute

WHY = {
    'no_option_for_both': 'No ingredient change improves both the Nutri-Score and the carbon footprint of this recipe.',
    'recipe_breaks_user_restriction': 'This recipe already contains a food you excluded, so no change can make it suitable.',
    'not_scored': 'This recipe cannot be scored for both nutrition and sustainability.',
}


def _row(recipe_id, region, status, reason_code=None, **extra):
    row = dict(recipe_id=recipe_id, mode='combined', region=region, version='live', source='live', status=status, is_adapted=status == 'adapted',
               reason_code=reason_code, original=None, adapted=None, swap=None, benefit=None, provenance={'source': 'live', 'text': 'code_line_only'})
    row.update(extra)
    return row


def _change(c):
    """A change of either engine in the stored `swap` shape."""
    if 'to_label' not in c:
        return c
    return {'position': c['position'], 'operation': 'SWAP_FOOD', 'category': 'co2_swap', 'source_line': c['source_line'],
            'matched_label': c['from_label'], 'candidate_label': sl.cook_label(c['to_label'], c['source_line']), 'record_label': c['to_label'],
            'half': c['partial'],
            'weight_before_g': c['weight_before_g'], 'weight_after_g': c['weight_after_g']}


def _new_line(text, change):
    label, weight = na.cook_name(change.get('candidate_label')), change.get('weight_after_g')
    if change.get('half') or change.get('category') == 'half_wholemeal_flour':
        return f'{text}  →  replace half with {label}'
    if label and change.get('operation') != 'REDUCE_AMOUNT':
        return f'{text}  →  use {label}'
    return f'{text}  →  use {round(weight)} g' if isinstance(weight, (int, float)) else f'{text}  →  use less'


def _old_food(c):
    m = sl.OLD_FOODS.search((c.get('source_line') or '') + ' ' + (c.get('matched_label') or ''))
    return m.group(1).lower() if m else sl.L.food_word(c.get('source_line') or c.get('matched_label') or '')


def _tip(changes, best):
    """What changes and by how much, in one sentence of code (the model is never involved)."""
    parts = []
    for c in changes:
        old = _old_food(c)
        new = na.cook_name(c.get('candidate_label'))
        parts.append(f'half of the {old} with {new}' if c.get('half') or c.get('category') == 'half_wholemeal_flour'
                     else f'less {old}' if c.get('operation') == 'REDUCE_AMOUNT' else f'the {old} with {new}' if new else f'the {old}')
    verb = 'We use ' if all(p.startswith('less') for p in parts) else 'We replace '
    grade = (f"improves from {best['grade_before']} to {best['grade_after']}" if best['grade_after'] != best['grade_before']
             else f"improves by {best['points_gained']} points")
    return f"{verb}{' and '.join(parts)}: the Nutri-Score {grade} and the footprint falls by {round(-best['co2_change_pct'])}% (CO2e per serving)."


def build_row(recipe_id, region, title, lines, steps, best):
    """lines: {position: original text}; best: the choice of `combined.substitute`."""
    changes = [_change(c) for c in best['changes']]
    adapted, changed = dict(lines), []
    for change in changes:
        positions = change['position'] if isinstance(change['position'], list) else [change['position']]
        for position in positions:
            adapted[position] = _new_line(lines[position], change)
            changed.append(position)
    order = list(lines)
    return _row(recipe_id, region, 'adapted', swap=changes,
                original=dict(title=title, lines=list(lines.values()), steps=steps),
                adapted=dict(title=title, lines=list(adapted.values()), steps=steps, changed_positions=sorted(order.index(p) for p in changed)),
                benefit=dict(facet='combined', tip=_tip(changes, best), tip_source='code',
                             swap=[{'from': _old_food(c), 'to': na.cook_name(c.get('candidate_label'))} for c in changes if c.get('candidate_label')],
                             metric={k: best[k] for k in ('grade_before', 'grade_after', 'points_gained', 'co2_change_pct', 'kcal_change')}))


def adapt_active_recipe(recipe_id, region, allergens=(), diet=None):
    """Read-only, deterministic, no model calls."""
    from recipe_wrangler.repositories import matching_store as store
    from recipe_wrangler.tools import fetch_recipe_info as fetch

    from .comparison_store import ComparisonLoadError, load_active_snapshot
    from .enhancement_pipeline import _verify_source_binding
    from .nutrition_adaptation_llm import STEP_NUMBER, flat_steps
    from .service import _region_to_source
    region = region.upper()
    source = _region_to_source(region)
    try:
        before = store.active_profile(recipe_id, source, include_provenance=True)
        if not before:
            raise ComparisonLoadError('no_active_profile')
        snapshot = load_active_snapshot(recipe_id, source, allow_input_estimates=True)
        if snapshot.run_id != before['run_id']:
            raise ComparisonLoadError('snapshot_run_differs')
        recipe = fetch.fetch_recipe_info_by_id(recipe_id)
        _verify_source_binding(snapshot, recipe, before['profile'])
    except ComparisonLoadError as error:
        return _row(recipe_id, region, 'not_scored', 'not_scored', provenance={'source': 'live', 'reason': error.reason})
    title = recipe.get('title') or recipe_id
    texts = {i.position: i.original_text or i.name or '' for i in snapshot.ingredients}
    own = na.user_restriction_problems(list(texts.values()), allergens, diet)
    if own:
        return _row(recipe_id, region, 'not_suitable_for_user', 'recipe_breaks_user_restriction', offending=own)
    case = {'recipe_id': recipe_id, 'region': source, 'title': title}
    records = na.release_records(snapshot.release_id)
    key = (snapshot.release_id, source)
    if key not in sl._POOLS:
        sl._POOLS[key] = sa._pool(records, source, sl.label_factor_for)
    screen = na.screen_production_swaps(snapshot, before['profile'])
    screen['live_run_id'] = before['run_id']
    nutrition = na.adapt_snapshot(case, screen, snapshot, before['profile'], recipe, records, allergens, diet)
    green = sa.adapt(case, snapshot, recipe, records, lambda n, w, lab, cid: sl.item_factor_for(n, w, source, lab, cid),
                     sl.label_factor_for, pool=sl._POOLS[key], allergens=allergens, diet=diet)
    evaluator, error = na.make_evaluator(snapshot, before['profile'])
    if evaluator is None or green.get('co2_total') is None:
        return _row(recipe_id, region, 'not_scored', 'not_scored', provenance={'source': 'live', 'reason': error or green.get('reason')})
    factors = {}
    for i in snapshot.ingredients:
        weight = i.quantity.weight_g or 0
        label = (i.composition.provenance.get('candidate') or {}).get('document', '') if i.composition else ''
        candidate_id = (i.composition.provenance.get('candidate_id') or '') if i.composition else ''
        factors[i.position] = (weight, sl.item_factor_for(i.name or i.original_text or '', weight, source, label, candidate_id)[0])
    best = substitute(nutrition['candidate_pack'], green.get('candidates', []), evaluator['evaluate'], factors,
                      {r['candidate_id']: r['v'] for r in records}, sl.label_factor_for, green['co2_total'], snapshot.serves or 1)
    if best is None:
        return _row(recipe_id, region, 'no_suggestion', 'no_option_for_both')
    return build_row(recipe_id, region, title, texts, [STEP_NUMBER.sub('', s) for s in flat_steps(recipe.get('instructions'))], best)
