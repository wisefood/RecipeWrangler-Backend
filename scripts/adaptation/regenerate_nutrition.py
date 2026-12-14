"""Re-run the nutrition engine (current rules) and the LLM rewrite for stored nutrition rows, and store the result.

    uv run python scripts/adaptation/regenerate_nutrition.py --diff            # read-only, no LLM: what would change, per row
    uv run python scripts/adaptation/regenerate_nutrition.py --from-diff       # write only the rows the diff found different
    uv run python scripts/adaptation/regenerate_nutrition.py [--limit N] [--recipe ID] [--cap USD] [--dry]

Per row: engine outcome 'adapted' -> LLM choice and rewrite (hosted OpenRouter, capped ledger; the code card when the rewrite fails validation),
'enriched' -> a serve-with row, anything else -> no_suggestion or not_scored. A stored swap that the engine still offers is
kept as it is (its reviewed text stays; only the version changes): the LLM runs only for rows whose change no longer exists. `answer` is cleared; run review_steps.py and then
precompute_answers.py afterwards. One failing recipe does not stop the run. Take a pg_dump of recipe_adaptations first."""
import argparse
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import text

from recipe_wrangler.services.adaptation.comparison_store import load_active_snapshot
from recipe_wrangler.services.adaptation.nutrition_adaptation import adapt_active_recipe, live_row
from recipe_wrangler.services.adaptation.nutrition_adaptation_llm import CappedOpenRouter, run_llm_stages
from recipe_wrangler.services.adaptation.service import _region_to_source
from recipe_wrangler.tools import fetch_recipe_info as fetch
from recipe_wrangler.utils.nutrition_postgres import get_engine

VERSION = '2026-12-09'
DIFF = Path('/home/karvanitis/RecipeWrangler-Backend/analysis/adaptation/regenerate_nutrition_diff.jsonl')
LEDGER = Path('/home/karvanitis/RecipeWrangler-Backend/analysis/adaptation/regenerate_nutrition_ledger.json')
UPSERT = text('''INSERT INTO recipe_adaptations (recipe_id, mode, region, version, status, reason_code, original, adapted, swap, benefit, provenance, answer)
    VALUES (:recipe_id, 'nutrition', :region, :version, :status, :reason_code, CAST(:original AS jsonb), CAST(:adapted AS jsonb), CAST(:swap AS jsonb),
            CAST(:benefit AS jsonb), CAST(:provenance AS jsonb), NULL)
    ON CONFLICT (recipe_id, mode, region) DO UPDATE SET version = EXCLUDED.version, status = EXCLUDED.status, reason_code = EXCLUDED.reason_code,
    original = EXCLUDED.original, adapted = EXCLUDED.adapted, swap = EXCLUDED.swap, benefit = EXCLUDED.benefit, provenance = EXCLUDED.provenance,
    answer = NULL, updated_at = now()''')
SOURCE = 'Nutri-Score (original algorithm), regional composition table then EU'


def signature(changes):
    changes = [changes] if isinstance(changes, dict) else (changes or [])
    return frozenset((str(c.get('position')), c.get('category'), c.get('candidate_id') or c.get('candidate_label')) for c in changes)


REMOVED = ('REDUCE_AMOUNT', 'half_wholemeal_flour')  # owner, 9 Dec: no 'use less', flour is replaced whole


def parts(swap):
    swap = [swap] if isinstance(swap, dict) else (swap or [])
    return [c for c in swap if c]


def affected(stored):
    """A stored adapted row whose change contains a removed mechanism; every other row keeps its text."""
    return stored['status'] == 'adapted' and any(c.get('operation') == 'REDUCE_AMOUNT' or c.get('category') == 'half_wholemeal_flour' for c in parts(stored['swap']))


def keep_swap_part(stored, result):
    """The stored swap without its cuts (half flour counts as the whole-flour swap), when the engine still offers exactly that."""
    key = lambda changes: frozenset((str(c.get('position')), (c.get('category') or '').replace('half_wholemeal_flour', 'wholemeal_flour')) for c in changes)
    keep = [c for c in parts(stored['swap']) if c.get('operation') != 'REDUCE_AMOUNT']
    return [c for c in result['candidate_pack'] if keep and key(c['changes']) == key(keep)]


def still_offered(stored, result):
    """True when the stored swap is one of the candidates the engine offers now."""
    return stored is not None and stored['status'] == 'adapted' and result['outcome'] == 'adapted' and \
        any(signature(c['changes']) == signature(stored['swap']) for c in result['candidate_pack'])


def build_row(recipe_id, region, client, stored=None):
    source = _region_to_source(region)
    result = adapt_active_recipe(recipe_id, source)
    if still_offered(stored, result):
        return None
    if result['outcome'] == 'adapted' and (only := keep_swap_part(stored, result)):
        result = dict(result, candidate_pack=only)
    row = live_row(result, region)
    if result['outcome'] == 'enriched':
        row['swap'][0]['category'] = 'add_' + result['enrichment']['gates']['gap']
    if result['outcome'] == 'adapted':
        snapshot = load_active_snapshot(recipe_id, source, allow_input_estimates=True)
        items = sorted(snapshot.ingredients, key=lambda i: i.position)
        lines = [{'position': i.position, 'text': i.original_text or i.name or '', 'weight_g': i.quantity.weight_g} for i in items]
        llm = run_llm_stages(result, fetch.fetch_recipe_info_by_id(recipe_id), lines, client)
        if llm['status'] == 'ok':
            new = {l['position']: l['new'] for l in llm['ingredient_lines']}
            candidate = llm['candidate']
            row.update(swap=candidate['changes'], benefit=llm['benefit'],
                       adapted=dict(title=llm['title'], lines=[new.get(l['position'], l['text']) for l in lines], steps=llm['instructions'], changed_positions=sorted(new)),
                       provenance=dict(row['provenance'], text='llm_rewrite', grade_before=candidate['grade_before'], grade_after=candidate['grade_after']))
        else:
            row['provenance'] = dict(row['provenance'], llm_status=llm['status'])
    row['provenance'] = dict(row['provenance'], source=SOURCE, native_region=region)
    assert not any('→' in x for x in (row['adapted'] or {}).get('lines', [])), 'an instruction arrow leaked into a line'
    return row


def diff(todo):
    """Engine only: what each stored row becomes under the current rules. Appends to DIFF, skips rows already in it."""
    DIFF.parent.mkdir(parents=True, exist_ok=True)
    done = {(d['recipe_id'], d['region']) for d in map(json.loads, DIFF.read_text().splitlines())} if DIFF.exists() else set()
    with DIFF.open('a') as out:
        for n, stored in enumerate(todo, 1):
            key = (stored['recipe_id'], stored['region'])
            if key in done:
                continue
            try:
                result = adapt_active_recipe(stored['recipe_id'], _region_to_source(stored['region']))
            except Exception as error:
                result = {'outcome': 'error:' + type(error).__name__}
            kind = 'kept' if still_offered(stored, result) else {'adapted': 'swap_changed', 'enriched': 'serve_with'}.get(result['outcome'], result['outcome'])
            now = [{k: c.get(k) for k in ('position', 'category', 'operation', 'candidate_label')} for c in (result.get('adaptation') or {}).get('changes', [])]
            before = stored['swap'] if isinstance(stored['swap'], list) else [stored['swap']]
            out.write(json.dumps({'recipe_id': key[0], 'region': key[1], 'class': kind, 'stored_status': stored['status'],
                                  'before': [{k: c.get(k) for k in ('position', 'category', 'operation', 'candidate_label', 'addition')} for c in before if c],
                                  'now': now, 'reason_code': result.get('reason_code')}) + '\n')
            out.flush()
            if n % 25 == 0:
                print(f'{n}/{len(todo)}', flush=True)
    print('diff written to', DIFF)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int)
    ap.add_argument('--recipe')
    ap.add_argument('--cap', default='0.40')
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--diff', action='store_true')
    ap.add_argument('--from-diff', action='store_true')
    args = ap.parse_args()
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    client = CappedOpenRouter(LEDGER, args.cap, 3000)
    with get_engine().connect() as c:
        todo = c.execute(text("SELECT recipe_id, region, status, swap FROM recipe_adaptations WHERE mode='nutrition' AND version <> :v" + (' AND recipe_id = :r' if args.recipe else '') +
                              ' ORDER BY region, recipe_id'), {'v': VERSION, 'r': args.recipe}).mappings().all()[:args.limit]
    if args.diff:
        return diff(todo)
    if args.from_diff:  # only the rows whose stored change contained a removed mechanism; other rows keep their reviewed text
        changed = {(d['recipe_id'], d['region']) for d in map(json.loads, DIFF.read_text().splitlines()) if d['class'] not in ('kept', 'failed')}
        todo = [r for r in todo if (r['recipe_id'], r['region']) in changed and affected(r)]
        print('rows to rewrite', len(todo), flush=True)
    seen = Counter()
    for n, stored in enumerate(todo, 1):
        recipe_id, region = stored['recipe_id'], stored['region']
        try:
            row = build_row(recipe_id, region, client, stored)
        except Exception as error:
            seen['FAILED ' + type(error).__name__] += 1
            print('FAILED', recipe_id, region, type(error).__name__, str(error)[:160], flush=True)
            if type(error).__name__ == 'BudgetExceeded':
                break
            continue
        if row is None:  # the stored swap is still offered: keep the row and its answer, mark it checked
            seen['kept (stored swap still offered)'] += 1
            if not args.dry:
                with get_engine().begin() as c:
                    c.execute(text("UPDATE recipe_adaptations SET version = :v WHERE recipe_id = :r AND mode = 'nutrition' AND region = :g"), {'v': VERSION, 'r': recipe_id, 'g': region})
            continue
        seen[(row['status'], (row['provenance'] or {}).get('text'), row.get('reason_code') if row['status'] != 'adapted' else None)] += 1
        if not args.dry:
            with get_engine().begin() as c:
                c.execute(UPSERT, dict(recipe_id=recipe_id, region=region, version=VERSION, status=row['status'], reason_code=row.get('reason_code'),
                                       **{k: json.dumps(row.get(k), ensure_ascii=False) for k in ('original', 'adapted', 'swap', 'benefit', 'provenance')}))
        if n % 20 == 0:
            print(f'{n}/{len(todo)}', dict(seen), flush=True)
    print('finished', dict(seen))


if __name__ == '__main__':
    main()
