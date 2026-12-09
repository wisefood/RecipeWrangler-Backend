"""An LLM reviews whether the steps of each stored swap still fit, and corrects them when they do not (hosted OpenRouter, capped ledger).

    uv run python scripts/adaptation/review_steps.py --mode sustainability [--limit N] [--cap USD] [--dry]

One call per distinct (steps, adapted steps, swap), applied to every row that shares it. The old steps are kept in provenance.steps_review
so a rewrite can be undone. Run precompute_answers.py afterwards so the stored answers pick the new steps up."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from recipe_wrangler.services.adaptation.nutrition_adaptation_llm import CappedOpenRouter, quantities
from recipe_wrangler.utils.nutrition_postgres import get_engine

LEDGER_DIR = Path('/home/karvanitis/RecipeWrangler-Backend/analysis/adaptation')
SYSTEM = (
    'You review a recipe adaptation. A food was swapped for another (or an amount was cut) and the ingredient lines are already changed. '
    'Decide whether the recipe steps still fit the adapted recipe: no step may name a removed food or an old amount, and the swap must not '
    'make a time, temperature or method in the steps wrong (for example chicken cooks faster than lamb, brown rice slower than white, '
    'lentils need simmering). Return JSON in the response_schema format. steps_fit=true when nothing needs to change. Otherwise steps_fit=false, '
    'problems lists what is wrong, and steps gives ALL steps again, exactly one per input step in the same order, copied word for word '
    'except the words that must change. Never add a quantity, time or temperature that is not already in the steps or ingredient lines; '
    'when a time or method is wrong, leave the number as it is and say it in notes instead. notes: a short cooking hint for the cook, '
    'only when this swap really changes how long or how the food must be cooked, written for this exact food and with no digits at all; '
    'otherwise an empty list. Do not hedge: report a problem only when you are sure it is one.')


class ReviewOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    steps_fit: bool
    problems: list[str] = Field(default_factory=list)
    steps: list[str] | None = None
    notes: list[str] = Field(default_factory=list)


META = re.compile(r'no change|not needed|was added|unchanged|as requested|as instructed', re.I)


def problems_with(out: ReviewOut, row) -> list[str]:
    bad = []
    if not out.steps_fit:
        if not out.steps or len(out.steps) != len(row['adapted']['steps']):
            bad.append('steps must list exactly one step per input step')
        else:
            # steps the code appended after the original ones (e.g. 'Serve with: ...') are never rewritten
            bad += [f'step {i} was added by the code and must stay as it is' for i, (s, now) in enumerate(zip(out.steps, row['adapted']['steps']), 1)
                    if i > len(row['original']['steps']) and s != now]
            bad += [f'step {i} contains a comment instead of recipe text' for i, s in enumerate(out.steps, 1) if META.search(s) and not META.search(row['adapted']['steps'][i - 1])]
            allowed = quantities(' '.join(row['adapted']['steps'] + row['adapted']['lines']))
            bad += [f'step {i} adds a quantity not in the recipe' for i, s in enumerate(out.steps, 1) if quantities(s) - allowed]
    bad += ['notes must not contain digits' for n in out.notes if re.search(r'\d', n)]
    return bad


def review(client, row, key):
    user = {'title': row['original']['title'], 'swap': row['swap'], 'ingredient_lines_before': row['original']['lines'],
            'ingredient_lines_after': row['adapted']['lines'], 'steps_before': row['original']['steps'],
            'steps_now': row['adapted']['steps'], 'response_schema': ReviewOut.model_json_schema()}
    messages = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': json.dumps(user, ensure_ascii=False)}]
    client.case = key[:12]
    for _ in range(2):
        try:
            out = ReviewOut.model_validate_json(client(messages, 'ReviewOut', 1500))
            bad = problems_with(out, row)
        except ValueError as error:
            out, bad = None, [str(error)[:200]]
        if not bad:
            return out
        messages[1]['content'] = json.dumps(dict(user, previous_answer_was_rejected_because=bad), ensure_ascii=False)
    return None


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
