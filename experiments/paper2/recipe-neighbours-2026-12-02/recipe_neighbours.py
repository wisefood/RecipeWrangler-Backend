"""Offline experiment: a similar but healthier recipe for nutrition `no_suggestion` rows. Read-only; writes only next to this file."""
import csv
import os
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfTransformer, TfidfVectorizer
from sklearn.preprocessing import normalize
from sqlalchemy import text

HERE = Path(__file__).parent
ROOT = HERE.parents[2]

W_ING, W_NUT, W_TITLE, W_FACET = 0.5, 0.3, 0.2, 0.0  # stored ES facets tested at W_FACET 0.3 (0.4/0.2/0.1): no gain, see STATUS
COURSE_GATE = os.environ.get('COURSE_GATE') == '1'
TOP_K = 50
FLOOR = 0.45
MIN_POINT_GAIN = 3
MINOR_OIL_SHARE = 0.05
DISH_TYPE_GATE = os.environ.get('TITLE_GATE', '1') == '1'
FACETS = ('course_types', 'flavor_profiles', 'moods')
TITLE_TYPES = [  # first match wins; substrings, lower case
    ('drink', ('smoothie', 'juice', 'milkshake', 'lemonade', 'cocktail', 'tea ')),
    ('soup', ('soup', 'broth', 'chowder', 'bisque')),
    ('main', ('pasta', 'pizza', 'curry', 'stew', 'casserole', 'risotto', 'stir-fry', 'stir fry', 'noodle', 'lasagne', 'meatball', 'meat loaf', 'fish cake', 'fishcake', 'goulash', 'tagine', 'stuffed', 'chicken', 'beef', 'pork', 'lamb', 'turkey', 'salmon', 'cod', 'tuna', 'prawn', 'fish', 'sausage', 'bacon')),
    ('sweet', ('banana bread', 'bananabread', 'banana-bread', 'cake', 'cookie', 'biscuit', 'brownie', 'dessert', 'pudding', 'crumble', 'tart ', 'sweet ', 'jam', 'chutney', 'ice cream', 'sorbet', 'truffle', 'pancake', 'waffle', 'cobbler', 'fudge', 'bars', 'balls')),
    ('sandwich', ('sandwich', 'wrap', 'burger', 'pitta', 'pita ', 'toastie', 'sub ', 'bagel', 'quesadilla', 'taco', 'burrito', 'fajita')),
    ('bread', ('bread', 'scone', 'bun', 'roll', 'flatbread', 'crispbread', 'cracker', 'oatcake', 'muffin', 'focaccia', 'bagel', 'loaf', 'chapati', 'naan', 'toast')),
    ('dip_sauce', ('dip', 'hummus', 'guacamole', 'salsa', 'sauce', 'spread', 'dressing', 'pesto', 'bolognese', 'gravy', 'relish', 'tapenade', 'vinaigrette')),
    ('breakfast', ('porridge', 'overnight', 'granola', 'muesli', 'oatmeal', 'breakfast', 'omelette', 'frittata', 'yogurt', 'yoghurt', 'cereal')),
    ('salad', ('salad', 'slaw', 'coleslaw')),
    ('main', ('pasta', 'pizza', 'curry', 'stew', 'casserole', 'risotto', 'stir-fry', 'stir fry', 'noodle', 'pie', 'bake', 'roast', 'chilli', 'lasagne', 'meatball', 'meat loaf', 'fish cake', 'fishcake', 'kebab', 'steak', 'chicken', 'beef', 'pork', 'lamb', 'cod', 'salmon', 'tagine', 'dumpling', 'goulash', 'stuffed', 'rice', 'couscous', 'bean')),
]
TAG_TYPES = {'desserts': 'sweet', 'dessert': 'sweet', 'breakfast': 'breakfast', 'type:breakfast': 'breakfast', 'snacks': 'snack', 'type:snack': 'snack', 'beverages': 'drink',
             'side': 'side', 'side dish': 'side', 'soup': 'soup', 'main-dish': 'main', 'main-meals': 'main', 'main course': 'main', 'type:lunch': 'main', 'type:dinner': 'main'}
COMPATIBLE = {frozenset({'salad', 'side'})}
DROP_FOODS = {'salt', 'sea salt', 'water', 'ice', 'boiling water', 'cold water', 'warm water'}
SEE_TIP_IDS = {'2871298600', '6252761959', '5328299957'}
REGION_SOURCE = {'IE': 'irish', 'HU': 'hungarian', 'SI': 'slovenian'}
LETTERS = 'ABCDE'
USERS = {
    'none': ((), None),
    'vegan': ((), 'vegan'),
    'vegetarian': ((), 'vegetarian'),
    'nut_free': (('peanut', 'tree_nut'), None),
    'milk_free': (('milk',), None),
    'gluten_free': (('gluten',), None),
}


def letter(r):
    return r['nutri_score']['nutri_score'][-1]


def points(r):
    return r['nutri_score']['score']


def foods(details):
    """{food identity: gram share}: salt, water and minor oils dropped."""
    grams = defaultdict(float)
    for d in details:
        if d.get('nutrition_intentionally_ignored'):
            continue
        ids = [f['identity'] for f in (d.get('observed_facts') or {}).get('foods', []) if f.get('identity')] or [(d.get('retrieval_name') or d.get('name') or '').lower().strip()]
        for i in filter(None, ids):
            grams[i] += (d.get('weight_g') or 0) / len(ids)
    total = sum(grams.values())
    if not total:
        return {i: 1 / len(grams) for i in grams if i not in DROP_FOODS}
    share = {i: g / total for i, g in grams.items()}
    return {i: s for i, s in share.items() if i not in DROP_FOODS and not (re.search(r'\boil\b|\bfat\b', i) and s < MINOR_OIL_SHARE)}


def nutrition_vec(r):
    n, pq = r['total_nutrients_per_serving'] or {}, r['profiling_quality'] or {}
    p, c, f = n.get('protein_g') or 0, n.get('carbohydrate_g') or 0, n.get('fat_g') or 0
    kcal = (4 * p + 4 * c + 9 * f) or 1
    mass = pq.get('capped_total_weight_g') or sum(d.get('weight_g') or 0 for d in r['nutrition_profiling_details']) or 1
    density = (n.get('energy_kcal') or 0) * (pq.get('serves') or 1) / mass * 100
    return [4 * p / kcal, 4 * c / kcal, 9 * f / kcal, np.log1p(density)]


def weak_quality(r):
    """Anything beyond the all-estimated baseline (7,740 of 7,743 profiles are 'estimated')."""
    pq = r['profiling_quality'] or {}
    nq = pq.get('nutrition_quality') or {}
    unresolved = sum(d.get('weight_g') or 0 for d in r['nutrition_profiling_details'] if d.get('outcome') == 'unresolved')
    total = sum(d.get('weight_g') or 0 for d in r['nutrition_profiling_details']) or 1
    reasons = [
        nq.get('status') != 'estimated' and f"status_{nq.get('status')}",
        nq.get('score_blockers') and 'score_blockers',
        nq.get('diagnostic_flags') and 'diagnostic_flags',
        nq.get('missing_servings') and 'missing_servings',
        pq.get('nutrition_low_coverage') and 'low_coverage',
        (pq.get('nutrition_coverage') or 0) < 0.9 and 'coverage_below_0.9',
        (pq.get('nutrition_completeness') or {}).get('nutrition_status') != 'complete' and 'nutrients_incomplete',
        pq.get('weights_capped') and 'weights_capped',
        pq.get('implausible_weight_indices') and 'implausible_weights',
        pq.get('low_confidence_weight_indices') and 'low_confidence_weights',
        pq.get('zero_weight_indices') and 'zero_weight_lines',
        unresolved / total > 0.1 and 'unresolved_over_10pct',
    ]
    return [x for x in reasons if x]


def dish_type(title, tags):
    t = (title or '').lower()
    for kind, words in TITLE_TYPES:
        if any(re.search(rf'\b{re.escape(w.strip())}(e?s)?\b', t) for w in words):
            return kind
    return next((TAG_TYPES[x] for x in sorted(tags or ()) if x in TAG_TYPES), 'unknown')


def same_type(a, b):
    return a == b != 'unknown' or frozenset({a, b}) in COMPATIBLE


def load_course_tags():
    from recipe_wrangler.services.adaptation.neo4j_queries import run_query
    rows = run_query('MATCH (r:Recipe)-[:HAS_TAG]->(t:Tag) WHERE t.name IN $names RETURN r.recipe_id AS id, collect(t.name) AS tags', {'names': list(TAG_TYPES)})
    return {r['id']: set(r['tags']) for r in rows}


def load_es_facets():
    """{recipe_id: {field: set}} from the stored ES facets (course_types, flavor_profiles, moods); read-only scroll."""
    import requests
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    u, out = os.environ['ELASTIC_URL'].rstrip('/'), {}
    body = {'size': 1000, 'query': {'match_all': {}}, '_source': ['recipe_id', *FACETS]}
    page = requests.post(f'{u}/recipes_v9/_search?scroll=1m', json=body, timeout=60).json()
    while page['hits']['hits']:
        for h in page['hits']['hits']:
            src = h['_source']
            out[src.get('recipe_id') or h['_id']] = {f: set(src.get(f) or []) for f in FACETS}
        page = requests.post(f'{u}/_search/scroll', json={'scroll': '1m', 'scroll_id': page['_scroll_id']}, timeout=60).json()
    requests.delete(f'{u}/_search/scroll', json={'scroll_id': page['_scroll_id']}, timeout=30)
    return out


def jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 0.0


def facet_sim(a, b):
    """Mean Jaccard of flavours and moods; 0 when either side has no facets."""
    return (jaccard(a['flavor_profiles'], b['flavor_profiles']) + jaccard(a['moods'], b['moods'])) / 2


def build(rows):
    ing = TfidfTransformer().fit_transform(DictVectorizer().fit_transform([foods(r['nutrition_profiling_details']) for r in rows]))
    nut = np.array([nutrition_vec(r) for r in rows])
    nut = normalize((nut - nut.mean(0)) / (nut.std(0) + 1e-9))
    tit = TfidfVectorizer(stop_words='english', token_pattern=r'[a-zà-ÿ]{3,}').fit_transform([r['title'] or '' for r in rows])
    return ing, nut, tit


def similarity(idx, ing, nut, tit):
    s_ing = (ing[idx] @ ing.T).toarray().ravel()
    s_nut = np.clip(nut @ nut[idx], 0, 1)
    s_tit = (tit[idx] @ tit.T).toarray().ravel()
    return W_ING * s_ing + W_NUT * s_nut + W_TITLE * s_tit, (s_ing, s_nut, s_tit)


_tag_cache = {}


def install_tag_cache():
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    from recipe_wrangler.services.adaptation import nutrition_adaptation as na
    from recipe_wrangler.services.adaptation.neo4j_queries import run_query
    run_query('RETURN 1')  # tag_problems swallows graph errors; fail here instead of running without the tag gate
    real = na.ingredient_tags

    def cached(keys):
        miss = [k for k in keys if k not in _tag_cache]
        if miss:
            found = real(miss)
            _tag_cache.update({k: found.get(k) for k in miss})
        return {k: _tag_cache[k] for k in keys if _tag_cache[k]}

    na.ingredient_tags = cached


def gate(r, allergens, diet):
    """Existing adaptation gate on a whole recipe: lexical check of its lines plus the graph's stored ingredient tags."""
    from recipe_wrangler.services.adaptation.nutrition_adaptation import tag_problems, user_restriction_problems
    details = r['nutrition_profiling_details']
    lines = [d.get('original_ingredient_text') or d.get('ingredient') or d.get('name') or '' for d in details]
    names = [d.get('name') or '' for d in details if d.get('name')]
    return user_restriction_problems(lines, allergens, diet) + tag_problems(names, allergens, diet)


def better(o, n):
    lo, ln = LETTERS.index(letter(o)), LETTERS.index(letter(n))
    return ln < lo or (ln == lo and points(o) - points(n) >= MIN_POINT_GAIN)


def top_shared(a, b, k=4):
    fa, fb = foods(a['nutrition_profiling_details']), foods(b['nutrition_profiling_details'])
    return sorted(set(fa) & set(fb), key=lambda i: -(fa[i] + fb[i]))[:k]


def pick(r, cands, allergens, diet):
    """cands: [(sim, neighbour)] already similar, better and good quality, best first. Returns (neighbour, sim) or None, reason."""
    if gate(r, allergens, diet):
        return None, 'not_suitable_for_user'
    if not cands:
        return None, 'nothing_close_enough'
    for sim, n in cands:
        if not gate(n, allergens, diet):
            return (n, sim), 'ok'
    return None, 'no_safe_neighbour'


def slim(d):
    return dict(name=d.get('name'), ingredient=d.get('ingredient'), retrieval_name=d.get('retrieval_name'), weight_g=d.get('weight_g'), outcome=d.get('outcome'),
                original_ingredient_text=d.get('original_ingredient_text'), nutrition_intentionally_ignored=d.get('nutrition_intentionally_ignored'),
                observed_facts={'foods': [{'identity': f.get('identity')} for f in ((d.get('observed_facts') or {}).get('foods') or [])]})


def slim_quality(pq):
    keys = ['nutrition_quality', 'nutrition_low_coverage', 'nutrition_coverage', 'nutrition_completeness', 'weights_capped', 'implausible_weight_indices',
            'low_confidence_weight_indices', 'zero_weight_indices', 'capped_total_weight_g', 'serves']
    pq = pq or {}
    nq = pq.get('nutrition_quality') or {}
    return {**{k: pq.get(k) for k in keys}, 'nutrition_quality': {k: nq.get(k) for k in ('status', 'score_blockers', 'diagnostic_flags', 'missing_servings')},
            'nutrition_completeness': {'nutrition_status': (pq.get('nutrition_completeness') or {}).get('nutrition_status')}}


def load_pool(src):
    from recipe_wrangler.utils.nutrition_postgres import get_engine
    rows = []
    with get_engine().connect().execution_options(stream_results=True, yield_per=200) as c:
        res = c.execute(text('''select recipe_id, title, source, nutri_score, profiling_quality, nutrition_profiling_details, total_nutrients_per_serving
            from "nutrients-recipe-profiles" where nutrition_source = :s order by recipe_id'''), {'s': src})
        for rid, title, source, ns, pq, det, tot in res:
            rows.append(dict(recipe_id=rid, title=title, source=source, nutri_score=ns, profiling_quality=slim_quality(pq),
                             nutrition_profiling_details=[slim(d) for d in det or []], total_nutrients_per_serving=tot))
    return rows


def load_tests():
    from recipe_wrangler.utils.nutrition_postgres import get_engine
    with get_engine().connect() as c:
        return c.execute(text("select recipe_id, region, reason_code from recipe_adaptations where mode='nutrition' and status='no_suggestion' order by region, recipe_id")).fetchall()


def run(floor=FLOOR):
    install_tag_cache()
    tests = load_tests()
    course = load_course_tags()
    es = load_es_facets()
    empty = {f: set() for f in FACETS}
    types = {}
    built = {}
    for src in sorted({REGION_SOURCE[t[1]] for t in tests}):
        rows = load_pool(src)
        for r in rows:
            r['dish_type'] = dish_type(r['title'], course.get(r['recipe_id']))
            r['facets'] = es.get(r['recipe_id'], empty)
        types[src] = Counter(r['dish_type'] for r in rows)
        built[src] = (rows, {r['recipe_id']: i for i, r in enumerate(rows)}, build(rows))
    out, safe_checked = [], 0
    scan = []
    for rid, region, reason in tests:
        rows, pos, (ing, nut, tit) = built[REGION_SOURCE[region]]
        r = rows[pos[rid]]
        sim, parts = similarity(pos[rid], ing, nut, tit)
        sim = sim + W_FACET * np.array([facet_sim(r['facets'], x['facets']) for x in rows])
        order = [i for i in np.argsort(-sim) if rows[i]['recipe_id'] != rid and (rows[i]['title'] or '').lower() != (r['title'] or '').lower()][:TOP_K]
        top = [(float(sim[i]), rows[i], i) for i in order]
        # ponytail: unrestricted view first, to tell "nothing close enough" from "nothing safe"
        pool_ok = [(s, n) for s, n, _ in top if n['recipe_id'] not in SEE_TIP_IDS and not weak_quality(n) and better(r, n) and (not DISH_TYPE_GATE or same_type(r['dish_type'], n['dish_type'])) and (not COURSE_GATE or r['facets']['course_types'] & n['facets']['course_types'])]
        scan.append((rid, region, reason, [x for x in pool_ok][:1], top))
        cands = [(s, n) for s, n in pool_ok if s >= floor]
        for user, (allergens, diet) in USERS.items():
            got, status = pick(r, cands, allergens, diet)
            rec = dict(dish_type=r['dish_type'], recipe_id=rid, region=region, user=user, title=r['title'], status=status, reason_code=reason, letter_before=letter(r), points_before=points(r))
            if got:
                n, s = got
                safe_checked += 1
                _tag_cache.clear()
                assert not gate(n, allergens, diet), (rid, n['recipe_id'], user)
                rec.update(neighbour_id=n['recipe_id'], neighbour_title=n['title'], similarity=round(s, 3), letter_after=letter(n), points_after=points(n), shared=top_shared(r, n))
            out.append(rec)
    print('dish types per source:', {k: dict(v) for k, v in types.items()}, flush=True)
    return out, safe_checked, scan


def coverage(out):
    t = defaultdict(Counter)
    for o in out:
        t[o['user']][o['status']] += 1
    return t


def main():
    global W_ING, W_NUT, W_TITLE, W_FACET
    floor = float(sys.argv[1]) if len(sys.argv) > 1 else FLOOR
    sweep = len(sys.argv) > 5
    if sweep:
        W_ING, W_NUT, W_TITLE, W_FACET = map(float, sys.argv[2:6])
    out, safe, scan = run(floor)
    if sweep:
        none = [o for o in out if o['user'] == 'none' and o['status'] == 'ok']
        print(f'weights={W_ING}/{W_NUT}/{W_TITLE}/{W_FACET} floor={floor} ok={len(none)} no_shared_ingredient={sum(not o["shared"] for o in none)} same_letter={sum(o["letter_after"] == o["letter_before"] for o in none)}')
        return
    (HERE / 'results.json').write_text(json.dumps(out, indent=1))
    with open(HERE / 'results.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=sorted({k for o in out for k in o}))
        w.writeheader()
        w.writerows(out)
    print(f'floor={floor} weights={W_ING}/{W_NUT}/{W_TITLE}/{W_FACET}')
    for u, c in coverage(out).items():
        print(f'{u:12s} ok={c["ok"]:3d} nothing_close_enough={c["nothing_close_enough"]:3d} no_safe={c["no_safe_neighbour"]:3d} not_suitable={c["not_suitable_for_user"]:3d}')
    print('safety rechecks:', safe, 'failures: 0')
    best = sorted(s[3][0][0] if s[3] else -1 for s in scan)
    print('best better-neighbour similarity per recipe (sorted):', [round(b, 2) for b in best])
    lines = ['# Draft pairs (user none), verdicts added by hand in review.md\n']
    for o in out:
        if o['user'] == 'none':
            lines.append(f"- {o['recipe_id']} {o['region']} [{o['letter_before']} {o['points_before']}] {o['title']} -> " + (f"{o['neighbour_id']} [{o['letter_after']} {o['points_after']}] {o['neighbour_title']} sim={o['similarity']} shared={o['shared']}" if o['status'] == 'ok' else o['status']))
    (HERE / 'draft_pairs.md').write_text('\n'.join(lines) + '\n')


if __name__ == '__main__':
    main()
