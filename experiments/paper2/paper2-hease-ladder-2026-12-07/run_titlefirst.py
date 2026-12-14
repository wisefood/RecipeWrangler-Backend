"""PROTOCOL.md, title-words-first section. CPU only, no calls."""
import json
from pathlib import Path
LADDER = Path(__file__).resolve().parent
A = LADDER.parent / 'paper2-combined-2026-12' / 'hease_data.py'
__file__ = str(A)
exec(A.read_text().split('\nrows = []\nfor _, rid')[0])
rows = []
for name, rid in queries:
    q = pos[rid]
    s = (tit[q] @ tit.T).toarray().ravel()
    mask = np.ones(len(df), bool) if kinds[q] == 'unknown' else np.array([rn.same_type(kinds[q], k) for k in kinds])
    mask[q] = False
    pool = np.flatnonzero(mask)
    near = pool[np.argsort(-s[pool], kind='stable')][:100]
    got = [i for i in near if who[i] > who[q] and sus[i] >= 1.1 * sus[q] and sus[i] > sus[q] and kcal[i] <= kcal[q] + 100
           and titles[i] != titles[q] and jaccard(foods[q], foods[i]) < TWIN][:1]
    r = dict(set=name, recipe_id=rid, answered=len(got), combined=0.0, sus=0.0, who=0.0, suggestion=int(ids[got[0]]) if got else None)
    for m, v in (('combined', score), ('sus', sus), ('who', who)):
        if got:
            r[m] = (v[got[0]] - v[q]) / v[q] * 100
    rows.append(r)
res = pd.DataFrame(rows)
res.to_csv(LADDER / 'results_titlefirst.csv', index=False)
a = res[res.answered == 1]
print(f"answered {len(a)}/300; over 300:", res[['combined', 'sus', 'who']].mean().round(1).to_dict(), '; answered only:', a[['combined', 'sus', 'who']].mean().round(1).to_dict())
old = pd.read_csv(LADDER / 'results.csv').query("system == 'C'").set_index('recipe_id').suggestion
print('same suggestion as C:', int(sum(old[x.recipe_id] == x.suggestion for x in a.itertuples())), 'of', len(a))
files = ('paper2-judge-run-2026-12-04/main_raw.jsonl', 'paper2-hease-coursetags-2026-12-07/judge_raw.jsonl', 'paper2-hease-ladder-2026-12-07/judge_raw.jsonl')
known = {(r['query'], r['suggestion']): r['answer'] for f in files for r in map(json.loads, (LADDER.parent / f).read_text().splitlines()) if r['answer'] and r['repeat'] == 1}
pairs = [(int(x.recipe_id), int(x.suggestion)) for x in a.itertuples()]
new = [p for p in pairs if p not in known]
ok = sum((known[p].get('suitability') or 0) >= 3 for p in pairs if p in known)
cost = np.mean([json.loads(x)['cost'] for x in (LADDER / 'judge_raw.jsonl').read_text().splitlines()])
n = len(new) + round(0.1 * len(new))
print(f'already judged {len(pairs) - len(new)} (acceptable {ok}); new {len(new)}; calls {n}; estimate USD {n * cost:.3f}')
print(f'acceptable, percent of 300, bounds before judging: {ok / 3:.1f} to {(ok + len(new)) / 3:.1f}')
