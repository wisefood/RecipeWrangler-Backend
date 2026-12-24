"""Store the answer for every cost and time option on each recipe_adaptations row (column answer_options).

    uv run python scripts/adaptation/precompute_options.py compute DIR [--part I --parts N] [--limit N] [--mode M]   # code only, writes DIR/part*.jsonl; modes with cost in the name keep only their cheaper:* options
    uv run python scripts/adaptation/precompute_options.py review DIR --cap USD                          # LLM fits the steps to the new swaps
    uv run python scripts/adaptation/precompute_options.py save DIR                                      # writes Postgres

compute runs the API's own code (compute_adaptation_row) with search on, so a swap that does not fit an option is replaced by one that does.
All three are safe to re-run: compute skips what is in DIR, review skips what it has reviewed, save overwrites the column."""
import argparse
import glob
import hashlib
import json
import logging
import sys
import zlib
from pathlib import Path

from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from recipe_wrangler.repositories.recipe_adaptations import set_options
from recipe_wrangler.services.adaptation.adaptation_row import compute_adaptation_row
from recipe_wrangler.services.adaptation.combined import KEEP
from recipe_wrangler.utils.nutrition_postgres import get_engine

OPTIONS = [(cost, time) for cost in ('any', 'same', 'cheaper') for time in ('any', 'same', 'faster') if (cost, time) != ('any', 'any')]
logging.basicConfig(level=logging.CRITICAL)


def read(folder):
    for path in sorted(glob.glob(f'{folder}/part*.jsonl')):
        with open(path) as f:
            yield from map(json.loads, f)


def compute(args):
    with get_engine().connect() as c:
        rows = c.execute(text('SELECT recipe_id, mode, region FROM recipe_adaptations WHERE answer IS NOT NULL AND (CAST(:m AS text) IS NULL OR mode = :m) ORDER BY mode, recipe_id, region'),
                         {'m': args.mode}).all()
    done = {(r['recipe_id'], r['mode'], r['region']) for r in read(args.folder)}
    todo = [r for r in rows if zlib.crc32(r.recipe_id.encode()) % args.parts == args.part and tuple(r) not in done][:args.limit]
    failed = 0
    with open(f'{args.folder}/part{args.part}.jsonl', 'a') as out:
        for n, (recipe_id, mode, region) in enumerate(todo, 1):
            try:  # a row is written only with all its options
                answers = {f'{cost}:{time}': jsonable_encoder(compute_adaptation_row(recipe_id, mode, region, cost=cost, time=time, search=True))
                           for cost, time in OPTIONS if mode not in KEEP or cost == 'cheaper'}
                if any(a is None or a.get('status') in (None, 'pending', 'failed') for a in answers.values()):
                    raise ValueError('an option has no answer')
                out.write(json.dumps({'recipe_id': recipe_id, 'mode': mode, 'region': region, 'options': answers}) + '\n')
                out.flush()
            except Exception as exc:
                failed += 1
                print('FAILED', recipe_id, mode, region, type(exc).__name__, exc, flush=True)
            if n % 50 == 0:
                print(f'{n}/{len(todo)} failed={failed}', flush=True)
    print(f'finished {len(todo)} rows, failed={failed}')


def review_key(answer):
    return hashlib.sha256(json.dumps([answer['original'].get('steps'), answer['adapted'].get('lines'), answer['swap']], sort_keys=True).encode()).hexdigest()


def pending_reviews(rows):
    """{key: one answer} for every distinct new swap whose steps no model has looked at."""
    found = {}
    for row in rows:
        for answer in row['options'].values():
            if answer.get('status') == 'adapted' and (answer.get('provenance') or {}).get('needs_step_review') and answer['original'].get('steps'):
                found.setdefault(review_key(answer), answer)
    return found


def review(args):
    sys.path.insert(0, str(Path(__file__).parent))
    from review_steps import review as ask

    from recipe_wrangler.services.adaptation.nutrition_adaptation_llm import CappedOpenRouter
    groups = pending_reviews(read(args.folder))
    store = Path(args.folder) / 'reviews.json'
    reviews = json.loads(store.read_text()) if store.exists() else {}
    client = CappedOpenRouter(Path(args.folder) / 'review_ledger.json', args.cap, 1000)
    todo = [k for k in groups if k not in reviews]
    print(f'{len(groups)} distinct swaps, {len(todo)} to review', flush=True)
    for key in todo[:args.limit]:
        try:
            out = ask(client, groups[key], key)
        except Exception as error:
            print('STOPPED', type(error).__name__, error, flush=True)
            break
        if out is None:
            print('FAILED', groups[key]['recipe_id'], flush=True)
            continue
        notes = [n for n in out.notes if n.strip()]
        fit = out.steps_fit or out.steps == groups[key]['adapted']['steps']
        reviews[key] = {'steps_fit': fit, 'steps': None if fit else out.steps, 'problems': out.problems, 'notes': notes, 'model': client.model}
        store.write_text(json.dumps(reviews, indent=1))
        print(groups[key]['recipe_id'][:12], 'fit' if fit else 'REWRITE', [c.get('candidate_label') for c in groups[key]['swap']]
              if isinstance(groups[key]['swap'], list) else groups[key]['swap'].get('candidate_label'), flush=True)
    print(f'reviewed {len(reviews)} of {len(groups)}, rewritten {sum(not r["steps_fit"] for r in reviews.values())}')


def apply_review(answer, reviews):
    provenance = answer.get('provenance') or {}
    if not provenance.get('needs_step_review'):
        return answer
    if answer.get('status') != 'adapted':  # the swap found by the search gave way to similar recipes: no steps to review
        return dict(answer, provenance={k: v for k, v in provenance.items() if k != 'needs_step_review'})
    got = reviews.get(review_key(answer))
    if got is None:  # unreviewed: the answer keeps the original steps and says so
        return answer
    provenance = {k: v for k, v in provenance.items() if k != 'needs_step_review'}
    provenance['steps_review'] = {k: got[k] for k in ('steps_fit', 'problems', 'model')}
    adapted = answer['adapted'] if got['steps_fit'] else dict(answer['adapted'], steps=got['steps'])
    benefit = answer['benefit']
    swaps = answer['swap'] if isinstance(answer['swap'], list) else [answer['swap']]
    ready = all(str(c.get('candidate_label')).startswith(('tinned ', 'canned ', 'cooked ')) for c in swaps)  # the model's timing notes are wrong for these
    if got['notes'] and not ready:
        benefit = dict(benefit, notes=list(benefit.get('notes') or []) + [{'kind': 'method', 'text': n} for n in got['notes']])
    return dict(answer, adapted=adapted, benefit=benefit, provenance=provenance)


def save(args):
    store = Path(args.folder) / 'reviews.json'
    reviews = json.loads(store.read_text()) if store.exists() else {}
    saved = unreviewed = 0
    for row in read(args.folder):
        options = {k: apply_review(a, reviews) for k, a in row['options'].items()}
        unreviewed += sum((a.get('provenance') or {}).get('needs_step_review', False) for a in options.values())
        set_options(row['recipe_id'], row['mode'], row['region'], options)
        saved += 1
    print(f'saved {saved} rows, {unreviewed} option answers with unreviewed steps')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('stage', choices=('compute', 'review', 'save'))
    ap.add_argument('folder')
    ap.add_argument('--part', type=int, default=0)
    ap.add_argument('--parts', type=int, default=1)
    ap.add_argument('--limit', type=int)
    ap.add_argument('--cap', default='0.20')
    ap.add_argument('--mode')
    args = ap.parse_args()
    Path(args.folder).mkdir(parents=True, exist_ok=True)
    {'compute': compute, 'review': review, 'save': save}[args.stage](args)


if __name__ == '__main__':
    main()
