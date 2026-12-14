"""PROTOCOL.md. CPU only, no model, no calls."""
import json
from pathlib import Path
LADDER = Path(__file__).resolve().parent
A = LADDER.parent / 'paper2-combined-2026-12' / 'hease_data.py'
__file__ = str(A)
exec(A.read_text().split('\nrows = []\nfor _, rid')[0])
COURSE = set('main-dish side-dishes desserts soups-stews salads appetizers snacks breakfast breads beverages sauces condiments-etc'.split())
course = [set(ast.literal_eval(g)) & COURSE for g in tags]
draw = np.random.default_rng(20261207)
rows = []
for name, rid in queries:
    q = pos[rid]
    s = (tit[q] @ tit.T).toarray().ravel()
    if course[q]:
        mask = np.array([bool(course[q] & c) for c in course])
    elif kinds[q] != 'unknown':
        mask = np.array([rn.same_type(kinds[q], k) for k in kinds])
    else:
        mask = np.ones(len(df), bool)
    mask[q] = False
    pool = np.flatnonzero(mask)
    rand = draw.choice(pool, 100, replace=False)
    near = pool[np.argsort(-s[pool], kind='stable')][:100]
    passed = [i for i in near if who[i] > who[q] and sus[i] >= 1.1 * sus[q] and sus[i] > sus[q] and kcal[i] <= kcal[q] + 100
              and titles[i] != titles[q] and jaccard(foods[q], foods[i]) < TWIN]
    ranked = rand[np.argsort(-score[rand], kind='stable')]
    for system, k, got in (('A', 10, ranked[:10]), ('A', 1, ranked[:1]), ('C', 1, np.array(passed[:1], int))):
        r = dict(set=name, recipe_id=rid, system=system, k=k, answered=int(len(got) > 0), combined=0.0, sus=0.0, who=0.0, query=titles[q],
                 pick=titles[got[0]] if len(got) else '', suggestion=int(ids[got[0]]) if len(got) else None)
        if len(got):
            for m, v in (('combined', score), ('sus', sus), ('who', who)):
                r[m] = (v[got].mean() - v[q]) / v[q] * 100
            r.update(title=s[got].mean(), word=np.mean(s[got] > 0))
        rows.append(r)
res = pd.DataFrame(rows)
res.to_csv(LADDER / 'results.csv', index=False)
print(res.groupby(['k', 'system'])[['answered', 'combined', 'sus', 'who', 'title', 'word']].agg({'answered': 'sum', 'combined': 'mean', 'sus': 'mean', 'who': 'mean', 'title': 'mean', 'word': 'mean'}).round(3).to_string())
an = LADDER.parent
done = {(r['query'], r['suggestion']) for f in ('paper2-judge-run-2026-12-04/main_raw.jsonl', 'paper2-hease-coursetags-2026-12-07/judge_raw.jsonl')
        for r in map(json.loads, (an / f).read_text().splitlines()) if r['answer']}
new = set()
for system in ('A', 'C'):
    p = {(int(x.recipe_id), int(x.suggestion)) for x in res[(res.system == system) & (res.k == 1) & (res.answered == 1)].itertuples()}
    print(f'{system}: {len(p)} pairs, {len(p - done)} not yet judged')
    new |= p - done
n = len(new)
cost = [json.loads(x)['cost'] for x in (an / 'paper2-hease-coursetags-2026-12-07/judge_raw.jsonl').read_text().splitlines()]
print(f'new pairs {n}, calls with 10% repeats {n + round(0.1 * n)}, estimate USD {(n + round(0.1 * n)) * np.mean(cost):.3f}')
