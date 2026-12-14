"""Scores the ladder: HeASe, A, B, C. Share of 300; no answer counts as not acceptable. No calls."""
import json
from pathlib import Path

import pandas as pd
from scipy.stats import binomtest

LD = Path(__file__).resolve().parent
read = lambda p: [json.loads(x) for x in p.read_text().splitlines()]
new = read(LD / 'judge_raw.jsonl')
old = read(LD.parent / 'paper2-judge-run-2026-12-04/main_raw.jsonl') + read(LD.parent / 'paper2-hease-coursetags-2026-12-07/judge_raw.jsonl')
first = {(r['query'], r['suggestion']): r['answer'] for r in old + new if r['repeat'] == 1 and r['answer']}
links = json.loads((LD.parent / 'paper2-hease-coursetags-2026-12-07/judge_links.json').read_text()) + json.loads((LD / 'judge_links.json').read_text())
t = pd.DataFrame(links).replace({'system': {'new': 'B'}})
ans = [first.get((x.query, x.suggestion), {}) for x in t.itertuples()]
suit = [a.get('suitability') if isinstance(a.get('suitability'), int) else 0 for a in ans]
t = t.assign(acceptable=[s >= 3 for s in suit], same_kind=[a.get('same_kind') == 'yes' for a in ans], scored1=[s == 1 for s in suit], missing=[not s for s in suit])
queries = pd.read_csv(LD / 'results.csv').recipe_id.unique()
order = ['HeASe', 'A', 'B', 'C']
W = {m: t.pivot(index='query', columns='system', values=m).reindex(index=queries, columns=order).fillna(False).astype(bool) for m in ('acceptable', 'same_kind', 'scored1', 'missing')}
print('percent of 300')
print(pd.DataFrame({m: 100 * w.mean() for m, w in W.items()}).round(1).to_string())
answered = t[t.system == 'C']
print(f'C, answered only (n={len(answered)}): acceptable {100 * answered.acceptable.mean():.1f}, same_kind {100 * answered.same_kind.mean():.1f}')
for m in ('acceptable', 'same_kind'):
    for x, y in (('A', 'HeASe'), ('B', 'A'), ('C', 'B')):
        p, q = int((W[m][x] & ~W[m][y]).sum()), int((~W[m][x] & W[m][y]).sum())
        print(f'{m} {x} - {y}: {100 * (p - q) / len(queries):+.1f} points, only {x} {p}, only {y} {q}, McNemar p={binomtest(p, p + q).pvalue:.2g}')
rep = [(r['answer'], first[(r['query'], r['suggestion'])]) for r in new if r['repeat'] == 2 and r['answer']]
print(f"repeats {len(rep)}: suitability within 1 {sum(abs(a['suitability'] - b['suitability']) <= 1 for a, b in rep)}, same side of 3+ {sum((a['suitability'] >= 3) == (b['suitability'] >= 3) for a, b in rep)}")
