"""Scores judge.py (4 December answers reused for repeated pairs). No calls."""
import json
from pathlib import Path

import pandas as pd
from scipy.stats import binomtest

D = Path(__file__).parent
load = lambda p: [json.loads(x) for x in p.read_text().splitlines()]
old, raw = load(D.parent / 'paper2-judge-run-2026-12-04' / 'main_raw.jsonl'), load(D / 'judge_raw.jsonl')
links = pd.DataFrame(json.loads((D / 'judge_links.json').read_text()))
first = {(r['query'], r['suggestion']): r['answer'] or {} for r in old + raw if r['repeat'] == 1}
a = [first[(x.query, x.suggestion)] for x in links.itertuples()]
s = [v.get('suitability') if isinstance(v.get('suitability'), int) else 0 for v in a]
links = links.assign(suit3=[v >= 3 for v in s], suit4=[v >= 4 for v in s], scored1=[v == 1 for v in s], missing=[not v for v in s],
                     same_kind=[v.get('same_kind') == 'yes' for v in a])
links.to_csv(D / 'judge_scores.csv', index=False)
print(links.groupby('system')[['suit3', 'suit4', 'scored1', 'same_kind', 'missing']].mean().mul(100).round(1).to_string())
for m in ('suit3', 'same_kind'):
    w = links.pivot(index='query', columns='system', values=m)
    x, y = int((w['new'] & ~w['HeASe']).sum()), int((~w['new'] & w['HeASe']).sum())
    print(f'{m}: only ours {x}, only HeASe {y}, difference {100 * (x - y) / len(w):+.1f} points, exact McNemar p={binomtest(x, x + y).pvalue:.2g}')
both = [(r['answer'], first[(r['query'], r['suggestion'])]) for r in raw if r['repeat'] == 2 and r['answer']]
print(f"repeats {len(both)}: suitability within 1 {sum(abs(p['suitability'] - q['suitability']) <= 1 for p, q in both)}, "
      f"same side of 3+ {sum((p['suitability'] >= 3) == (q['suitability'] >= 3) for p, q in both)}")
