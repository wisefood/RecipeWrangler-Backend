"""Recompute the stored recipe CO2e from the names and weights of the nutrition lines (the current ones; the old CO2e lines kept
superseded weights), in Postgres and in the recipe search index.

Dry run unless --apply. Back up the profiles table first. Only the CO2e columns, the CO2e line details and the CO2e coverage
fields of `profiling_quality` are written; a recipe under MIN_SCORED_SHARE gets no footprint.
"""
import argparse
import json
import os

import requests
from sqlalchemy import text

from recipe_wrangler.tools.sustainability_calculator import MIN_SCORED_SHARE, sustainability_tool_vector
from recipe_wrangler.utils.nutrition_postgres import get_engine

TABLE = '"nutrients-recipe-profiles"'
ES_SCRIPT = """
if (params.sust.containsKey('doc')) { ctx._source.sust_per_serving = params.sust.doc } else { ctx._source.remove('sust_per_serving') }
if (ctx._source.profiles != null) { for (p in ctx._source.profiles) { p.sust_per_serving = params.sust.get(p.nutrition_source) } }
"""


def recompute(row):
    lines = row['lines']
    weights = [float(x.get('weight_g') or 0) for x in lines]
    old_total, old_serving = row['total'], row['per_serving']
    energy, energy_serving = row['energy'], row['energy_serving']  # the servings the nutrition figures use
    serves = (energy / energy_serving if energy and energy_serving
              else old_total / old_serving if old_total and old_serving else (row['quality'] or {}).get('serves'))
    res = sustainability_tool_vector.func(title=row['title'] or '', ingredient_names=[x.get('ingredient') or x.get('name') or '' for x in lines], weights=weights,
                                          serves=serves, region=row['nutrition_source'],
                                          matched_labels=[x.get('matched_nutritional_ingredient') for x in lines],
                                          candidate_ids=[x.get('selected_candidate_id') for x in lines])
    mass = sum(weights)
    coverage = round(sum(x['weight_g'] for x in res['details'] if x['cf_val'] is not None) / mass, 4) if mass else 0.0
    low = coverage < MIN_SCORED_SHARE
    total = None if low else res['total_sustainability']
    per_kg = None
    if not low and row['per_kg'] and old_total and row['old_mass']:  # same cooked-weight yield as before, on the current weights
        per_kg = total / (old_total / row['per_kg'] * mass / row['old_mass'])
    return dict(recipe_id=row['recipe_id'], nutrition_source=row['nutrition_source'], total=total,
                per_serving=None if low else res['total_sustainability_per_serving'], per_kg=per_kg,
                details=json.dumps(res['details']),
                quality=json.dumps({**(row['quality'] or {}), 'sustainability_coverage': coverage, 'sustainability_low_coverage': low}))


def search_values(results):
    """recipe_id -> {nutrition_source: value, 'doc': the EU value, else the first one}."""
    out = {}
    for r in sorted(results, key=lambda r: (r['recipe_id'], r['nutrition_source'] != 'eu', r['nutrition_source'])):
        values = out.setdefault(r['recipe_id'], {})
        if r['per_serving'] is not None:
            values[r['nutrition_source']] = r['per_serving']
            values.setdefault('doc', r['per_serving'])
    return out


def update_index(values, index):
    url = os.getenv('ELASTIC_URL', 'http://localhost:9200').rstrip('/')
    auth = ('elastic', os.environ['ELASTIC_PASSWORD'])
    found = requests.post(f'{url}/{index}/_search', auth=auth, timeout=60,  # documents are keyed by urn; profiles by recipe_id or id
                          json={'size': 10000, '_source': ['id', 'recipe_id']}).json()['hits']
    if found['total']['value'] > len(found['hits']):
        raise RuntimeError('index larger than one page; page through it before updating')
    docs = {h['_id']: next((values[k] for k in (h['_source'].get('recipe_id'), h['_source'].get('id')) if k in values), None) for h in found['hits']}
    ids = [i for i, v in docs.items() if v is not None]
    updated, missing = 0, len(values) - len(ids)
    for start in range(0, len(ids), 500):
        body = ''.join(json.dumps({'update': {'_id': i}}) + '\n' + json.dumps({'script': {'source': ES_SCRIPT, 'params': {'sust': docs[i]}}}) + '\n'
                       for i in ids[start:start + 500])
        response = requests.post(f'{url}/{index}/_bulk', data=body, auth=auth, headers={'Content-Type': 'application/x-ndjson'}, timeout=120)
        response.raise_for_status()
        for item in response.json()['items']:
            status = item['update']['status']
            if status >= 300:
                raise RuntimeError(item['update'])
            else:
                updated += 1
    requests.post(f'{url}/{index}/_refresh', auth=auth, timeout=60).raise_for_status()
    return updated, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--index', default='recipes')
    args = parser.parse_args()
    with get_engine().connect() as conn:
        rows = conn.execute(text(f'''select recipe_id, nutrition_source, title, total_sustainability total, total_sustainability_per_serving per_serving,
            sustainability_per_kg per_kg, nutrition_profiling_details lines,
            (total_nutrients->>'energy_kcal')::float energy, (total_nutrients_per_serving->>'energy_kcal')::float energy_serving,
            jsonb_typeof(sustainability_profiling_details) = 'array' had_co2,
            (select sum((x->>'weight_g')::float) from jsonb_array_elements(case when jsonb_typeof(sustainability_profiling_details) = 'array'
                then sustainability_profiling_details else '[]' end) x) old_mass, profiling_quality quality from {TABLE}''')).mappings().all()
    results = [recompute(r) for r in rows if r['had_co2'] and isinstance(r['lines'], list) and r['lines']]
    print(f"rows {len(rows)}, recomputed {len(results)}, without a footprint {sum(r['per_serving'] is None for r in results)}")
    values = search_values(results)
    print(f"recipes {len(values)}, without a footprint {sum('doc' not in v for v in values.values())}")
    if not args.apply:
        return
    with get_engine().begin() as conn:
        conn.execute(text(f'''update {TABLE} set total_sustainability = :total, total_sustainability_per_serving = :per_serving,
            sustainability_per_kg = :per_kg, sustainability_profiling_details = cast(:details as jsonb), profiling_quality = cast(:quality as jsonb)
            where recipe_id = :recipe_id and nutrition_source = :nutrition_source'''), results)
    print('postgres updated')
    print('search index updated %d, not in index %d' % update_index(values, args.index))


if __name__ == '__main__':
    main()
