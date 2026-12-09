"""The user's cost (same or cheaper) and similar-time options, and the fallback when there is no substitution: similar recipes that do better on the mode's goal."""
from __future__ import annotations

import re

from recipe_wrangler.pricing.cost_calculator import calculate_recipe_cost_profile
from recipe_wrangler.pricing.recipe_cost_categories import load_recipe_cost_calibration
from recipe_wrangler.tools import es_recipe_search as es

from .combined import MAX_EXTRA_KCAL, MIN_CO2_CUT, MIN_POINTS
from .dish_type import dish_type, same_type


# words that say nothing about which dish it is
FILLER = frozenset('a an and the with of in on for to or from my our style easy quick simple homemade healthy recipe'.split())


def dish_words(title):
    return ' '.join(w for w in re.findall(r'[^\W\d_]+', title.lower()) if w not in FILLER)


def _search(body):
    settings = es.get_settings()
    url = f"{settings.elastic_url}/{settings.elastic_index}/_search"
    return es.post_query_with_retry(url, body, timeout=settings.elastic_timeout).json()['hits']['hits']


def recipe_doc(recipe_id):
    hits = _search({'size': 1, 'query': {'term': {'recipe_id': recipe_id}},
                    '_source': ['title', 'course_types', 'duration', 'cost_category', 'sust_per_serving', 'serves', 'nutri_points_*', 'nutri_score_*']})
    return hits[0]['_source'] if hits else None


COST_ORDER = ('low', 'medium', 'high')


def time_range(minutes):
    """The original's time or less."""
    return {'gte': 1, 'lte': minutes}


def swap_cost_check(recipe_id, row):
    """'same', 'lower', 'changed' (to a higher one) or 'unknown': the cost category of the recipe's priced lines before and after the swap, in the row's region.
    Within the same category a visible saving per serving (the old cost engine's floors) also counts as 'lower'."""
    lines, serves = _profile_lines(recipe_id, row['region'])
    changes = row.get('swap') or []
    changes = [changes] if isinstance(changes, dict) else changes
    after = {line['position']: dict(line) for line in lines}
    swapped, matched = [], False  # lines that got another food: only these need a price on both sides
    for change in changes:
        positions = change.get('position')
        positions = positions if isinstance(positions, list) else [positions]
        weights = change.get('weight_after_g')
        weights = weights if isinstance(weights, list) else [weights] * len(positions)
        label = change.get('candidate_label') or change.get('record_label')
        for position, weight in zip(positions, weights):
            if position not in after:
                return 'unknown'
            matched = True
            key = position
            if label and (change.get('half') or change.get('half_lentils') or change.get('category') == 'half_wholemeal_flour'):
                half = (after[position].get('weight_g') or 0) / 2
                after[position]['weight_g'] = half
                key = ('new', position)
                after[key] = {'position': key, 'name': label, 'weight_g': half}
            else:
                if label:
                    after[position] = {'position': position, 'name': label, 'weight_g': after[position].get('weight_g')}
                if weight is not None:
                    after[position]['weight_g'] = weight
            if label:
                swapped.append((position, key))
    if not matched or not serves:
        return 'unknown'
    calibration = load_recipe_cost_calibration(row['region'])
    old, new = (calculate_recipe_cost_profile(items, serves, row['region'], calibration=calibration)
                for items in (lines, list(after.values())))
    priced = [{r['position'] for r in p['ingredients'] if r['cost_status'] == 'costed'} for p in (old, new)]
    old_at, new_at = ({key: i for i, key in enumerate(keys)} for keys in ([x['position'] for x in lines], after))  # the calculator numbers lines by order
    categories = old.get('recipe_cost_category'), new.get('recipe_cost_category')
    if None in categories or any(old_at[old_key] not in priced[0] or new_at[new_key] not in priced[1] for old_key, new_key in swapped):
        return 'unknown'
    before, after_cost = (COST_ORDER.index(c) for c in categories)
    if after_cost != before:
        return 'lower' if after_cost < before else 'changed'
    from .service import COST_MIN_RECIPE_SAVING_SHARE, COST_MIN_SAVING_PER_SERVING_EUR
    eur_before, eur_after = (p['matched_cost_lower_bound_per_serving_eur'] for p in (old, new))  # unchanged lines cancel out
    saving = eur_before - eur_after
    return 'lower' if saving >= COST_MIN_SAVING_PER_SERVING_EUR and saving >= COST_MIN_RECIPE_SAVING_SHARE * eur_before else 'same'


def _profile_lines(recipe_id, region):
    from .service import _load_profile
    profile = _load_profile(recipe_id, region)
    return profile['nutrition_profiling_details'], (recipe_doc(recipe_id) or {}).get('serves')


def _same_dish(doc, candidates):
    """Candidates of the original's kind of dish, one per title. A dish of unknown kind is not filtered."""
    kind = dish_type(doc['title'], doc.get('course_types'))
    unique = {}
    for c in candidates:
        if kind == 'unknown' or same_type(kind, dish_type(c['title'], c.get('course_types'))):
            unique.setdefault(c['title'].strip().lower(), {k: v for k, v in c.items() if k != 'course_types'})
    return list(unique.values())


def _with_nutrients(recipes, region):
    """Each suggested recipe with the per-serving nutrients of its stored profile in this region."""
    stored = _profile_nutrients([r['recipe_id'] for r in recipes], region)
    return [dict(r, nutrients_per_serving=stored.get(r['recipe_id'])) for r in recipes]


def _calories(recipe_ids, region):
    """kcal per serving of each recipe's stored profile in this region."""
    stored = _profile_nutrients(recipe_ids, region)
    return {rid: float(n['energy_kcal']) for rid, n in stored.items() if n.get('energy_kcal') is not None}


def _profile_nutrients(recipe_ids, region):
    from sqlalchemy import text

    from recipe_wrangler.utils.nutrition_postgres import get_engine

    from .service import _region_to_source
    sql = text('SELECT recipe_id, total_nutrients_per_serving FROM "nutrients-recipe-profiles" '
               'WHERE recipe_id = ANY(:ids) AND nutrition_source = :source')
    with get_engine().connect() as conn:
        rows = conn.execute(sql, {'ids': list(recipe_ids), 'source': _region_to_source(region)}).all()
    return {rid: values for rid, values in rows if values is not None}


def _within_calories(recipe_id, region, candidates):
    """The combined pass rule: at most MAX_EXTRA_KCAL more per serving. Unknown calories never pass."""
    kcal = _calories([recipe_id] + [c['recipe_id'] for c in candidates], region)
    if recipe_id not in kcal:
        return []
    return [c for c in candidates if c['recipe_id'] in kcal and kcal[c['recipe_id']] <= kcal[recipe_id] + MAX_EXTRA_KCAL]


def similar_recipes(recipe_id, doc, mode, region, allergens=(), diet=None, cost='any', similar_time=False, limit=3):
    """Same kind of dish (title words, else course), most similar title first, better on the mode's goal. `cost='same'` keeps the original's cost category or a lower one,
    `cost='cheaper'` a strictly lower one; never a recipe of unknown cost (none when the original's cost is unknown);
    `similar_time` keeps its duration or less. A time limit the original has no value for cannot be applied."""
    region_code, region = region.upper(), es._resolve_region(region)
    points, co2 = f'nutri_points_{region}', 'sust_per_serving'
    goals = {'nutrition': (points,), 'sustainability': (co2,), 'combined': (points, co2)}[mode]
    words = dish_words(doc.get('title') or '')
    if not words or any(doc.get(g) is None for g in goals):
        return []
    better = [{'range': {g: {'lte': doc[g] - MIN_POINTS if g == points else doc[g] * (1 - MIN_CO2_CUT)}}} for g in goals]
    body = es.build_es_query(es.RecipeSearchConstraints(
        exclude_allergens=list(allergens), diet_tags=[diet] if diet else [],
        region=region, limit=100))
    query = body['query']['bool']
    query['must'].append({'match': {'title': {'query': words}}})
    body['sort'] = ['_score', {'id': 'asc'}]
    query['filter'].extend(better)
    query['must_not'].append({'term': {'recipe_id': recipe_id}})
    body['_source'] = ['recipe_id', 'title', 'course_types', 'duration', 'cost_category', 'sust_per_serving', f'nutri_score_{region}', *goals]
    if similar_time and doc.get('duration'):
        query['filter'].append({'range': {'duration': time_range(doc['duration'])}})
    if cost != 'any':
        if doc.get('cost_category') not in COST_ORDER:
            return []
        allowed = COST_ORDER[:COST_ORDER.index(doc['cost_category']) + (cost == 'same')]
        if not allowed:  # nothing is cheaper than 'low'
            return []
        query['filter'].append({'terms': {'cost_category': list(allowed)}})
    found = _same_dish(doc, [h['_source'] for h in _search(body)])
    if mode == 'combined':
        found = _within_calories(recipe_id, region_code, found)
    if not found:
        return []
    original, *found = _with_nutrients([{'recipe_id': recipe_id}] + found[:limit], region_code)
    return [dict(r, note=_note(doc, original.get('nutrients_per_serving'), r, region, mode)) for r in found]


# nutrient, wording, +1 when more is better; a note names at most two changes of 15% or more
NOTE_NUTRIENTS = (('saturated_fat_g', 'saturated fat', -1), ('sugar_g', 'sugar', -1), ('sodium_mg', 'sodium', -1),
                  ('energy_kcal', 'calories', -1), ('fibre_g', 'fibre', 1), ('protein_g', 'protein', 1))
NOTE_MIN_CHANGE = 0.15


def _note(doc, before, alt, region, mode):
    """One sentence, written in code from the stored numbers, on why this similar recipe is better than the original."""
    parts = []
    if mode in ('nutrition', 'combined'):
        grade, grade_alt = doc.get(f'nutri_score_{region}'), alt.get(f'nutri_score_{region}')
        if grade and grade_alt:
            parts.append(f'Nutri-Score {grade} to {grade_alt}' if grade != grade_alt else f'Also Nutri-Score {grade_alt}')
        after, changes = alt.get('nutrients_per_serving') or {}, []
        for key, name, good in NOTE_NUTRIENTS:
            if before and before.get(key) and after.get(key) is not None:
                change = (after[key] - before[key]) / before[key] * good
                if change >= NOTE_MIN_CHANGE:
                    ratio = after[key] / before[key]
                    changes.append((change, f'about {round(ratio)} times the {name}' if good > 0 and ratio >= 2.5
                                    else f"{round(change * 100)}% {'more' if good > 0 else 'less'} {name}"))
        parts += [text for _, text in sorted(changes, reverse=True)[:2]]
    if mode in ('sustainability', 'combined') and doc.get('sust_per_serving') and alt.get('sust_per_serving') is not None:
        cut = 1 - alt['sust_per_serving'] / doc['sust_per_serving']
        if cut > 0:
            parts.append(f'Reduces CO2e by {round(cut * 100)}% per serving ({alt["sust_per_serving"]:.2f} vs {doc["sust_per_serving"]:.2f} kg)')
    return ', '.join(parts) + '.' if parts else None
