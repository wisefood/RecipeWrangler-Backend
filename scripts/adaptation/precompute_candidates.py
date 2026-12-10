"""Store every swap candidate of each Living Lab recipe in its home region (table recipe_swap_candidates, alembic 0018). No model calls.

    NUTRITION_MATCHING_ASSET_ROOT=<repo with matcher files> uv run python scripts/adaptation/precompute_candidates.py [--parts 4 --part 0]

Recipes already stored are skipped, so a stopped run continues; --redo computes them again."""
import argparse
import time

from sqlalchemy import text

from recipe_wrangler.repositories.recipe_adaptations import set_candidates
from recipe_wrangler.services.adaptation.stored_swaps import build
from recipe_wrangler.utils.nutrition_postgres import get_engine


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--parts', type=int, default=1)
    ap.add_argument('--part', type=int, default=0)
    ap.add_argument('--limit', type=int)
    ap.add_argument('--redo', action='store_true')
    args = ap.parse_args()
    with get_engine().connect() as c:
        todo = c.execute(text("SELECT recipe_id, region FROM recipe_adaptations WHERE mode = 'nutrition' ORDER BY recipe_id, region")).all()
        done = set() if args.redo else set(c.execute(text('SELECT recipe_id, region FROM recipe_swap_candidates')).all())
    todo = [r for r in todo[args.part::args.parts] if r not in done][:args.limit]
    failed = 0
    for n, (recipe_id, region) in enumerate(todo, 1):
        started = time.time()
        try:
            data = build(recipe_id, region)
            set_candidates(recipe_id, region, data['run_id'], data)
            print(f"{n}/{len(todo)} {recipe_id} {region} nutrition={len(data['nutrition'])} "
                  f"co2={len(data['green'].get('candidates') or [])} {time.time() - started:.1f}s", flush=True)
        except Exception as error:  # one recipe must not stop the run
            failed += 1
            print(f'{n}/{len(todo)} {recipe_id} {region} FAILED {type(error).__name__}: {error}'[:300], flush=True)
    print(f'done={len(todo) - failed} failed={failed}')


if __name__ == '__main__':
    main()
