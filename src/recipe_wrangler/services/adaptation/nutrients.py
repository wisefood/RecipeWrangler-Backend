"""Nutrients per serving before and after an adaptation row's change, recalculated from the recipe's current profile."""
from __future__ import annotations

import re

from . import nutrition_adaptation as na
from . import nutrition_swap_rules as swap_rules

NAMES = {'carbs_g': 'carbohydrate_g'}  # evaluator key -> the name stored profiles use


def public(values):
    return {NAMES.get(k, k): None if v is None else round(v, 3) for k, v in values.items()}


def _record(records, change, region):
    """The composition record the change points to: its id, else its label (regional table first), else the addition rule."""
    found = [r for r in records if change.get('candidate_id') and r['candidate_id'] == change['candidate_id']]
    for label in (change.get('record_label'), change.get('candidate_label')):
        same = [r for r in records if label and r['label'] == label and all(r['v'].get(k) is not None for k in na.GUARDED)]
        found = found or na.regional_first(sorted(same, key=lambda r: r['candidate_id']), region)[0]
        found = found or [r for r in records if label and r['label'] == label]
    if not found and change.get('addition'):
        rx = next((rx for _, _, what, rx, _, _ in swap_rules.ADDITIONS if what == change['addition']), None)
        return na.addition_target(records, rx, region) if rx else None
    return found[0] if found else None


def edits_for(changes, weights, records, region, serves):
    """The row's `swap` as evaluator edits, or None when a change no longer fits the recipe or its food record is unknown."""
    edits = {}
    for change in changes:
        category = str(change.get('category'))
        if 'addition' in change or category.startswith('add_'):
            record = _record(records, change, region)
            if record is None:
                return None
            fvl = category in ('add_fruit_veg', 'add_fibre') or bool(re.search('vegetables|berries|lentils', change.get('addition', '')))
            fvl = fvl and not re.search(r'\boats?\b', record['label'], re.I)
            edits.setdefault('add', []).append((change['grams_per_serving'] * serves, record['v'], fvl))
            continue
        positions = change['position'] if isinstance(change['position'], list) else [change['position']]
        for n, position in enumerate(positions):
            pick = lambda v: v[n] if isinstance(v, list) else v
            before, after = pick(change.get('weight_before_g')), pick(change.get('weight_after_g'))
            weight = weights.get(position)
            if weight is None or (before is not None and abs(weight - before) > max(0.5, 0.01 * weight)):
                return None  # the profile changed since the row was written
            if after is None:
                after = weight * (1 - change.get('reduction_fraction', 0))
            if change.get('operation') == 'REDUCE_AMOUNT':
                edits[position] = [(after, None)]
                continue
            record = _record(records, change, region)
            if record is None:
                return None
            half = change.get('half') or change.get('half_lentils') or category == 'half_wholemeal_flour'
            edits[position] = [(weight / 2, None), (weight / 2, record['v'])] if half else [(after, record['v'])]
    return edits or None


def matches_text(changes, adapted):
    """Whether `swap` changes the same lines as the shown recipe; a row where it does not gets no recalculated nutrients."""
    positions = {p for c in changes if 'position' in c for p in (c['position'] if isinstance(c['position'], list) else [c['position']])}
    return not positions or positions == set((adapted or {}).get('changed_positions') or [])


def row_nutrients(row):
    """{'nutrients_per_serving': {before, after}, 'nutri_score': {before, after}} for an adapted row, or {} when it cannot be recalculated."""
    from recipe_wrangler.repositories import matching_store as store

    from .comparison_store import load_active_snapshot
    from .service import _region_to_source
    source = _region_to_source(row['region'])
    profile = store.active_profile(row['recipe_id'], source, include_provenance=True)
    if not profile:
        return {}
    snapshot = load_active_snapshot(row['recipe_id'], source, allow_input_estimates=True)
    evaluator, _ = na.make_evaluator(snapshot, profile['profile'])
    if evaluator is None:
        return {}
    changes = row['swap'] if isinstance(row['swap'], list) else [row['swap']]
    if row.get('mode') == 'nutrition' and not matches_text(changes, row.get('adapted')):
        return {}
    weights = {p: d['weight_g'] for p, d in evaluator['details'].items()}
    edits = edits_for(changes, weights, na.release_records(snapshot.release_id), source, snapshot.serves or 1)
    if edits is None or any(values is not None and any(values.get(k) is None for k in na.GUARDED)
                            for key, parts in edits.items() for values in (p[1] for p in parts)):
        return {}
    result = evaluator['evaluate'](edits, {})
    added = 'add' in edits  # an added side dilutes the per-100 g score, so no grade is claimed for it
    return {'nutrients_per_serving': {'before': public(result['before_per_serving']), 'after': public(result['after_per_serving'])},
            'nutri_score': {'before': result['grade_before'][-1], 'after': None if added else result['grade_after'][-1]}}
