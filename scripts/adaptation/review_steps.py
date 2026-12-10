"""An LLM reviews whether the steps of each stored swap still fit, and corrects them when they do not (hosted OpenRouter, capped ledger).

    uv run python scripts/adaptation/review_steps.py --mode sustainability [--limit N] [--cap USD] [--dry]

One call per distinct (steps, adapted steps, swap), applied to every row that shares it. The old steps are kept in provenance.steps_review
so a rewrite can be undone. Run precompute_answers.py afterwards so the stored answers pick the new steps up."""
import argparse
import hashlib
import json
from pathlib import Path

from sqlalchemy import text

from recipe_wrangler.services.adaptation.nutrition_adaptation_llm import CappedOpenRouter
from recipe_wrangler.services.adaptation.step_review import review
from recipe_wrangler.utils.nutrition_postgres import get_engine

LEDGER_DIR = Path('/home/karvanitis/RecipeWrangler-Backend/analysis/adaptation')
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', default='sustainability')
    ap.add_argument('--limit', type=int)
    ap.add_argument('--cap', default='0.25')
    ap.add_argument('--dry', action='store_true')
    args = ap.parse_args()
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    client = CappedOpenRouter(LEDGER_DIR / f'review_steps_{args.mode}_ledger.json', args.cap, 2000)
    with get_engine().connect() as c:
        rows = c.execute(text("SELECT recipe_id, region, original, adapted, swap FROM recipe_adaptations WHERE mode=:m AND status='adapted' "
                              "AND answer->>'status'='adapted' AND provenance->'steps_review' IS NULL "
                              "AND swap::text NOT LIKE '%\"category\": \"add\\_%' ORDER BY recipe_id, region"), {'m': args.mode}).mappings().all()
    groups = {}
    for r in rows:
        what = [(r['swap'] or {}).get(k) for k in ('matched_label', 'candidate_label')] if isinstance(r['swap'], dict) else r['swap']
        key = hashlib.sha256(json.dumps([r['original'].get('steps'), r['adapted'].get('steps'), what], sort_keys=True).encode()).hexdigest()
        groups.setdefault(key, []).append(r)
    done = rewritten = failed = 0
    for key, members in list(groups.items())[:args.limit]:
        row = members[0]
        try:
            out = review(client, row, key)
        except Exception as error:
            print('STOPPED', type(error).__name__, error, flush=True)
            break
        if out is None:
            failed += 1
            print('FAILED', row['recipe_id'], flush=True)
            continue
        out.notes = [n for n in out.notes if n.strip()]
        out.steps_fit = out.steps_fit or out.steps == row['adapted']['steps']
        rewritten += not out.steps_fit
        print(row['recipe_id'][:12], 'fit' if out.steps_fit else 'REWRITE', out.problems, out.notes, flush=True)
        if not out.steps_fit:
            for a, b in zip(row['adapted']['steps'], out.steps):
                if a != b:
                    print('   -', a[:160], '\n   +', b[:160], flush=True)
        done += 1
        if args.dry:
            continue
        with get_engine().begin() as c:
            for m in members:
                adapted = dict(m['adapted'], steps=out.steps) if not out.steps_fit else m['adapted']
                review_info = {'steps_fit': out.steps_fit, 'problems': out.problems, 'model': client.model,
                               **({'steps_before': m['adapted']['steps']} if not out.steps_fit else {})}
                c.execute(text("UPDATE recipe_adaptations SET adapted=CAST(:a AS jsonb), "
                               "benefit=jsonb_set(benefit, '{notes}', COALESCE(benefit->'notes','[]'::jsonb) || CAST(:n AS jsonb)), "
                               "provenance=jsonb_set(COALESCE(provenance,'{}'::jsonb), '{steps_review}', CAST(:p AS jsonb)) "
                               "WHERE recipe_id=:r AND mode=:m AND region=:g"),
                          {'a': json.dumps(adapted), 'n': json.dumps([{'kind': 'method', 'text': t} for t in out.notes]),
                           'p': json.dumps(review_info), 'r': m['recipe_id'], 'm': args.mode, 'g': m['region']})
    print(f'groups={len(groups)} reviewed={done} rewritten={rewritten} failed={failed}')


if __name__ == '__main__':
    main()
