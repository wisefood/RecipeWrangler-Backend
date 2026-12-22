"""The user's cost (same or cheaper) and similar-time options, and the fallback when there is no substitution: similar recipes that do better on the mode's goal."""
from __future__ import annotations

import re

from recipe_wrangler.pricing.cost_calculator import calculate_recipe_cost_profile
from recipe_wrangler.pricing.recipe_cost_categories import load_recipe_cost_calibration
from recipe_wrangler.tools import es_recipe_search as es

from .combined import KEEP, MAX_EXTRA_KCAL, MIN_CO2_CUT, MIN_POINTS
from .dish_type import dish_type, same_type


# words that say nothing about which dish it is
FILLER = frozenset('a an and the with of in on for to or from my our style easy quick simple homemade healthy recipe neven maguire'.split())


def dish_words(title):
    return ' '.join(w for w in re.findall(r'[^\W\d_]+', title.lower()) if len(w) > 1 and w not in FILLER)


# words that name the form of a dish; the words on one line mean the same form
FORMS = [re.compile(rf'\b({line})(e?s)?\b') for line in (
    'pasta|spaghetti|tagliatelle|penne|linguine|fusilli|macaroni|lasagne|lasagna|bolognese|carbonara', 'soup|chowder|bisque|broth',
    'salad|slaw|coleslaw', 'curry|curries|korma|masala|dh?ah?l', 'stew|casserole|goulash|tagine|hotpot', 'pie', 'tart|tarte|quiche', 'bake',
    'risotto', 'pizza', 'burger', 'wrap|burrito|quesadilla|taco|fajita', 'sandwich|toastie', 'stir[ -]fry|noodle', 'meatball', 'kebab|skewer',
    'omelette|frittata', 'porridge|oatmeal|oats', 'smoothie', 'pancake', 'muffin', 'cake', 'cookie|biscuit', 'bread|loaf', 'crumble',
    'sauce|gravy', 'dip|hummus')]


def _forms(title):
    return {i for i, form in enumerate(FORMS) if form.search(title.lower())}


def _search(body):
    settings = es.get_settings()
    url = f"{settings.elastic_url}/{settings.elastic_index}/_search"
    return es.post_query_with_retry(url, body, timeout=settings.elastic_timeout).json()['hits']['hits']


def recipe_doc(recipe_id):
    from recipe_wrangler.repositories.matching_store import inline_for

    inline = inline_for(recipe_id)
    if inline:
        return inline['doc']
    hits = _search({'size': 1, 'query': {'term': {'recipe_id': recipe_id}},
                    '_source': ['title', 'course_types', 'duration', 'cost_category', 'sust_per_serving', 'serves', 'nutri_points_*', 'nutri_score_*']})
    return hits[0]['_source'] if hits else None


COST_ORDER = ('low', 'medium', 'high')
MIN_SAVING_PER_SERVING_EUR = 0.05  # a swap is cheaper from this saving
MAX_EXTRA_PER_SERVING_EUR = 0.10  # and still the same price up to this much more
SEASONING = re.compile(r'^(sea |table )?salt\b|losalt|stock cube|\bmustard\b', re.I)
# a healthier version of the same food costs about the same, and the price sources list none of these
SAME_FOOD = [re.compile(p, re.I) for p in (r'pasta|spaghetti|tagliatelle|noodle', r'\bflour\b', r'\bbread\b', r'\bwraps?\b|tortilla', r'yogh?urt',
                                           r'cr[eè]me fra[iî]che', r'salami', r'frankfurter', r'sausage', r'bacon', r'couscous', r'coconut milk',
                                           r'\bjam\b', r'ketchup', r'chick ?pea')]
# swap labels the catalogue knows under a plainer name. ponytail: cooked pulses are priced per kg as dry, which only overstates the new food
PRICE_AS = {'cooked lentils': 'lentils', 'Chick pea, boiled/cooked in water': 'chickpeas'}


def time_range(minutes, time):
    """`same`: the original's time or less. `faster`: less than it."""
    return {'gte': 1, 'lt' if time == 'faster' else 'lte': minutes}


def swap_cost_check(recipe_id, row):
    """'lower', 'same', 'changed' (noticeably dearer) or 'unknown': what the changed lines cost per serving before and after the swap, in the
    row's region. Unchanged lines need no price, and seasonings are left out because they cannot move it."""
    lines, serves = _profile_lines(recipe_id, row['region'])
    return changes_cost(lines, serves, row['region'], row.get('swap'))


def price_filter(recipe_id, region, cost):
    """`price_ok(changes)` for an engine: True when those changes fit the user's cost option."""
    lines, serves = _profile_lines(recipe_id, region)
    accepted = ('lower',) if cost == 'cheaper' else ('same', 'lower')
    seen = {}

    def price_ok(changes):
        key = tuple((str(c.get('position')), c.get('candidate_label'), str(c.get('weight_after_g')), c.get('category')) for c in changes)
        if key not in seen:
            seen[key] = changes_cost(lines, serves, region, changes) in accepted
        return seen[key]

    return price_ok


def changes_cost(lines, serves, region, changes):
    """`swap_cost_check` for changes that are not stored yet."""
    by_position = {line['position']: line for line in lines}
    changes = changes or []
    changes = [changes] if isinstance(changes, dict) else changes
    old, new = {}, {}  # position -> line before, lines after
    must_price = []  # (position, side, index) of the lines that got another food: these need a price on both sides
    matched = False
    for change in changes:
        positions = change.get('position')
        positions = positions if isinstance(positions, list) else [positions]
        weights = change.get('weight_after_g')
        weights = weights if isinstance(weights, list) else [weights] * len(positions)
        label = change.get('candidate_label') or change.get('record_label')
        for position, weight in zip(positions, weights):
            line = by_position.get(position)
            if line is None:
                return 'unknown'
            matched = True
            if SEASONING.search(label or line.get('name') or '') or (label and _same_food(line.get('name') or '', label)):
                continue
            old[position] = line
            if label and (change.get('half') or change.get('half_lentils') or change.get('category') == 'half_wholemeal_flour'):
                half = (line.get('weight_g') or 0) / 2
                new[position] = [dict(line, weight_g=half), {'name': PRICE_AS.get(label, label), 'weight_g': half}]
            else:
                new[position] = [{'name': PRICE_AS.get(label, label) or line.get('name'), 'weight_g': line.get('weight_g') if weight is None else weight}]
            if label:
                must_price += [(position, 0, 0), (position, 1, len(new[position]) - 1)]
    if not matched or not serves:
        return 'unknown'
    if not old:
        return 'same'
    calibration = load_recipe_cost_calibration(region)
    sides = [[((p, 0), line) for p, line in old.items()], [((p, i), line) for p in old for i, line in enumerate(new[p])]]
    priced, totals = [], []
    for side in sides:
        profile = calculate_recipe_cost_profile([dict(line, position=n) for n, (_, line) in enumerate(side)], serves, region,
                                                calibration=calibration)
        priced.append({key for (key, _), result in zip(side, profile['ingredients']) if result['cost_status'] == 'costed'})
        totals.append(profile['matched_cost_lower_bound_per_serving_eur'] or 0)
    if any((position, index) not in priced[side] for position, side, index in must_price):
        return 'unknown'
    difference = round(totals[1] - totals[0], 4)
    if difference <= -MIN_SAVING_PER_SERVING_EUR:
        return 'lower'
    return 'changed' if difference > MAX_EXTRA_PER_SERVING_EUR else 'same'


def _same_food(old, new):
    return any(p.search(old) and p.search(new) for p in SAME_FOOD)


def _profile_lines(recipe_id, region):
    from recipe_wrangler.repositories.matching_store import inline_for

    from .service import _load_profile
    inline = inline_for(recipe_id)
    if inline:
        return inline['active']['profile']['details'], inline['recipe']['serves']
    profile = _load_profile(recipe_id, region)
    return profile['nutrition_profiling_details'], (recipe_doc(recipe_id) or {}).get('serves')


def _same_dish(doc, candidates):
    """Candidates of the original's kind of dish, one per title. A dish of unknown kind is not filtered by kind.
    When the title names a form (pasta, soup, tart), a candidate must have it too: a shared ingredient is not enough."""
    kind = dish_type(doc['title'], doc.get('course_types'))
    forms = _forms(doc['title'])
    unique = {}
    for c in candidates:
        if forms and not forms & _forms(c['title']):
            continue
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
    found = {rid: values for rid, values in rows if values is not None}
    from recipe_wrangler.repositories.matching_store import inline_for

    for rid in recipe_ids:  # a recipe we do not store: its own numbers, from the request
        inline = inline_for(rid)
        if inline and inline['active']['nutrition_source'] == _region_to_source(region):
            found[rid] = inline['active']['profile']['clean_totals_per_serving']
    return found


def _within_calories(recipe_id, region, candidates):
    """The combined pass rule: at most MAX_EXTRA_KCAL more per serving. Unknown calories never pass."""
    kcal = _calories([recipe_id] + [c['recipe_id'] for c in candidates], region)
    if recipe_id not in kcal:
        return []
    return [c for c in candidates if c['recipe_id'] in kcal and kcal[c['recipe_id']] <= kcal[recipe_id] + MAX_EXTRA_KCAL]


def similar_recipes(recipe_id, doc, mode, region, allergens=(), diet=None, cost='any', time='any', limit=3):
    """Same kind of dish (title words, else course), most similar title first, better on the mode's goal. `cost='same'` keeps the original's cost category or a lower one,
    `cost='cheaper'` a strictly lower one; never a recipe of unknown cost (none when the original's cost is unknown);
    `time='same'` keeps its duration or less, `time='faster'` needs less (none when the original's duration is unknown)."""
    region_code, region = region.upper(), es._resolve_region(region)
    points, co2 = f'nutri_points_{region}', 'sust_per_serving'
    goals = {'nutrition': (points,), 'sustainability': (co2,), 'combined': (points, co2), **{m: (points, co2) for m in KEEP}}[mode]
    words = dish_words(doc.get('title') or '')
    if not words or any(doc.get(g) is None for g in goals):
        return []
    keep = {g for g, least in zip((points, co2), KEEP.get(mode, ())) if not least}  # a goal the user did not pick: no worse, not better
    better = [{'range': {g: {'lte': doc[g] if g in keep else doc[g] - MIN_POINTS if g == points else doc[g] * (1 - MIN_CO2_CUT)}}} for g in goals]
    body = es.build_es_query(es.RecipeSearchConstraints(
        exclude_allergens=list(allergens), diet_tags=[diet] if diet else [],
        region=region, limit=100))
    query = body['query']['bool']
    query['must'].append({'match': {'title': {'query': words}}})
    body['sort'] = ['_score', {'id': 'asc'}]
    query['filter'].extend(better)
    query['must_not'].append({'term': {'recipe_id': recipe_id}})
    body['_source'] = ['recipe_id', 'title', 'course_types', 'duration', 'cost_category', 'sust_per_serving', f'nutri_score_{region}', *goals]
    if time == 'faster' and not doc.get('duration'):
        return []
    if time != 'any' and doc.get('duration'):
        query['filter'].append({'range': {'duration': time_range(doc['duration'], time)}})
    if cost != 'any':
        if doc.get('cost_category') not in COST_ORDER:
            return []
        allowed = COST_ORDER[:COST_ORDER.index(doc['cost_category']) + (cost == 'same')]
        if not allowed:  # nothing is cheaper than 'low'
            return []
        query['filter'].append({'terms': {'cost_category': list(allowed)}})
    found = _same_dish(doc, [h['_source'] for h in _search(body)])
    if mode == 'combined' or mode in KEEP:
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
    if mode in ('nutrition', 'combined', 'nutrition_cost'):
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
    if mode in KEEP and doc.get('cost_category') and alt.get('cost_category'):
        parts.append(f"Lower cost category ({doc['cost_category']} to {alt['cost_category']})")
    if mode in ('sustainability', 'combined', 'sustainability_cost') and doc.get('sust_per_serving') and alt.get('sust_per_serving') is not None:
        cut = 1 - alt['sust_per_serving'] / doc['sust_per_serving']
        if cut > 0:
            parts.append(f'Reduces CO2e by {round(cut * 100)}% per serving ({alt["sust_per_serving"]:.2f} vs {doc["sust_per_serving"]:.2f} kg)')
    return ', '.join(parts) + '.' if parts else None
