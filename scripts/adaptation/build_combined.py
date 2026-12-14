"""Store the combined (nutrition and sustainability together) rows measured by the shard runs.

    uv run python scripts/adaptation/build_combined.py --glob 'analysis/adaptation/combined_swaps_v3_shard_*.jsonl' [--apply]

Each shard line holds the row `combined_live.adapt_active_recipe` returned. Then run precompute_answers.py --mode combined,
review_steps.py --mode combined and precompute_answers.py again. The table needs alembic revision 20261209_0016 first."""
import argparse
import glob
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts' / 'sustainability'))
from load_adaptations import apply as upsert  # noqa: E402

VERSION = '2026-12-09'
KEEP = ('recipe_id', 'mode', 'region', 'status', 'reason_code', 'original', 'adapted', 'swap', 'benefit', 'provenance')


def load(pattern):
    rows = {}
    for path in sorted(glob.glob(pattern)):
        for line in open(path):
            rec = json.loads(line)
            if rec.get('row'):  # a recipe whose run raised has no row
                rows[rec['recipe_id']] = dict({k: rec['row'].get(k) for k in KEEP}, version=VERSION)
    return list(rows.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--glob', required=True)
    ap.add_argument('--apply', action='store_true')
    args = ap.parse_args()
    rows = load(args.glob)
    assert all(r['status'] in ('adapted', 'no_suggestion', 'not_scored') for r in rows), 'status the table does not allow'
    assert all(all(r[k] for k in ('original', 'adapted', 'swap', 'benefit')) for r in rows if r['status'] == 'adapted')
    assert not [r for r in rows if r['status'] == 'adapted' and any('→' in line for line in r['adapted']['lines'])], 'an instruction arrow leaked into a line'
    print(len(rows), 'rows', dict(Counter((r['region'], r['status']) for r in rows)))
    if args.apply:
        upsert(rows)
        print('upserted into recipe_adaptations')


if __name__ == '__main__':
    main()
