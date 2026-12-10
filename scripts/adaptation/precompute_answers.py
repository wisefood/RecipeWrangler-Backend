"""Store the answer to an unrestricted request (no allergens, diet, cost or time option) on each recipe_adaptations row.

    uv run python scripts/adaptation/precompute_answers.py --mode nutrition [--limit N] [--recipe ID]

Runs the same code as the API (compute_adaptation_row), so the stored answer is what the API would have returned: the swap and rewrite,
or similar recipes. Safe to re-run; one failing recipe does not stop the run. Needs the Postgres and Elasticsearch settings of the API."""
import argparse
import logging

from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from recipe_wrangler.repositories.recipe_adaptations import set_answer
from recipe_wrangler.services.adaptation.adaptation_row import compute_adaptation_row
from recipe_wrangler.utils.nutrition_postgres import get_engine

logging.basicConfig(level=logging.WARNING)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', default='nutrition')
    ap.add_argument('--limit', type=int)
    ap.add_argument('--recipe')
    args = ap.parse_args()
    sql = 'SELECT recipe_id, region FROM recipe_adaptations WHERE mode = :m' + (' AND recipe_id = :r' if args.recipe else '') + ' ORDER BY region, recipe_id'
    with get_engine().connect() as c:
        rows = c.execute(text(sql), {'m': args.mode, 'r': args.recipe}).all()[:args.limit]
    done = failed = 0
    for recipe_id, region in rows:
        try:
            answer = jsonable_encoder(compute_adaptation_row(recipe_id, args.mode, region))
            if answer.get('status') in (None, 'pending', 'failed'):
                raise ValueError(f"status {answer.get('status')}")
            set_answer(recipe_id, args.mode, region, answer)
            done += 1
        except Exception as exc:
            failed += 1
            print('FAILED', recipe_id, region, exc, flush=True)
        if (done + failed) % 25 == 0:
            print(f'{done + failed}/{len(rows)} done={done} failed={failed}', flush=True)
    print(f'finished done={done} failed={failed}')


if __name__ == '__main__':
    main()
