"""Store the rows of a mode with the Cheaper goal (--mode cost, nutrition_cost or sustainability_cost): `combined_live.adapt_cheaper` for every recipe that has a combined row, in all 4 regions.

    uv run python scripts/adaptation/build_cost.py compute DIR --mode M [--part I --parts N] [--limit N]   # code only, writes DIR/part*.jsonl
    uv run python scripts/adaptation/build_cost.py save DIR --mode M [--apply]                               # dry run unless --apply

Then: precompute_answers.py --mode M, review_steps.py --mode M --cap USD, precompute_answers.py --mode M,
precompute_options.py compute|review|save DIR2 --mode M. compute skips what DIR already holds, save overwrites the same keys."""
import argparse
import glob
import json
import logging
import sys
import zlib
from collections import Counter
from pathlib import Path

from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from recipe_wrangler.services.adaptation.combined import KEEP as MODES
from recipe_wrangler.services.adaptation.combined_live import adapt_cheaper
from recipe_wrangler.utils.nutrition_postgres import get_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts' / 'sustainability'))
logging.basicConfig(level=logging.CRITICAL)
REGIONS = ('IE', 'HU', 'SI', 'EU')
VERSION = '2026-12-22'
KEEP = ('recipe_id', 'mode', 'region', 'status', 'reason_code', 'original', 'adapted', 'swap', 'benefit', 'provenance')


def read(folder):
    for path in sorted(glob.glob(f'{folder}/part*.jsonl')):
        with open(path) as f:
            yield from map(json.loads, f)


def compute(args):
    with get_engine().connect() as c:
        ids = [r[0] for r in c.execute(text("SELECT DISTINCT recipe_id FROM recipe_adaptations WHERE mode = 'combined' ORDER BY recipe_id"))]
    done = {(r['recipe_id'], r['region']) for r in read(args.folder)}
    mine = [i for i in ids if zlib.crc32(i.encode()) % args.parts == args.part][:args.limit]
    todo = [(i, g) for i in mine for g in REGIONS if (i, g) not in done]
    failed = 0
    with open(f'{args.folder}/part{args.part}.jsonl', 'a') as out:
        for n, (recipe_id, region) in enumerate(todo, 1):
            try:
                row = adapt_cheaper(recipe_id, region, mode=args.mode)
                if row.get('status') == 'failed':  # never store a run the engine could not complete
                    row = dict(row, status='not_scored', is_adapted=False)
                out.write(json.dumps({'recipe_id': recipe_id, 'region': region, 'row': jsonable_encoder(row)}) + '\n')
                out.flush()
            except Exception as exc:
                failed += 1
                print('FAILED', recipe_id, region, type(exc).__name__, exc, flush=True)
            if n % 100 == 0:
                print(f'{n}/{len(todo)} failed={failed}', flush=True)
    print(f'finished {len(todo)} rows, failed={failed}')


def save(args):
    from load_adaptations import apply
    rows = {}
    for rec in read(args.folder):
        rows[rec['recipe_id'], rec['region']] = dict({k: rec['row'].get(k) for k in KEEP}, version=VERSION)
    rows = list(rows.values())
    assert all(r['mode'] == args.mode and r['status'] in ('adapted', 'no_suggestion', 'not_scored') for r in rows), 'a row the table does not allow'
    assert all(all(r[k] for k in ('original', 'adapted', 'swap', 'benefit')) for r in rows if r['status'] == 'adapted')
    print(len(rows), 'rows', dict(sorted(Counter((r['region'], r['status']) for r in rows).items())))
    if args.apply:
        apply(rows)
        print('upserted into recipe_adaptations')
    else:
        print('dry run: database not touched')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('stage', choices=('compute', 'save'))
    ap.add_argument('folder')
    ap.add_argument('--mode', required=True, choices=MODES)
    ap.add_argument('--part', type=int, default=0)
    ap.add_argument('--parts', type=int, default=1)
    ap.add_argument('--limit', type=int)
    ap.add_argument('--apply', action='store_true')
    args = ap.parse_args()
    Path(args.folder).mkdir(parents=True, exist_ok=True)
    {'compute': compute, 'save': save}[args.stage](args)


if __name__ == '__main__':
    main()
