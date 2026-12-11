"""Acceptable AND healthier AND greener, top suggestion, percent of 300. No calls."""
from pathlib import Path
import json
import pandas as pd
from scipy.stats import binomtest
LD = Path(__file__).resolve().parent
CT = LD.parent / 'paper2-hease-coursetags-2026-12-07'
read = lambda p: [json.loads(x) for x in p.read_text().splitlines()]
raw = read(LD.parent / 'paper2-judge-run-2026-12-04/main_raw.jsonl') + read(CT / 'judge_raw.jsonl') + read(LD / 'judge_raw.jsonl')
first = {(r['query'], r['suggestion']): r['answer'] for r in raw if r['repeat'] == 1 and r['answer']}
links = pd.DataFrame(json.loads((CT / 'judge_links.json').read_text()) + json.loads((LD / 'judge_links.json').read_text())).replace({'system': {'new': 'B'}})
links['ok'] = [(first[(x.query, x.suggestion)].get('suitability') or 0) >= 3 for x in links.itertuples()]
res = pd.concat([pd.read_csv(CT / 'results.csv').query("system != 'current'").replace({'system': {'new': 'B'}}), pd.read_csv(LD / 'results.csv')]).query('k == 1')
m = res.merge(links, left_on=['recipe_id', 'system'], right_on=['query', 'system'], how='left')
m['ok'] = m.ok.eq(True)
m['better'] = (m.who > 0) & (m.sus > 0)
m['joint'] = m.ok & m.better
print((100 * m.groupby('system')[['ok', 'better', 'joint']].mean()).round(1).to_string())
w = m.pivot(index='recipe_id', columns='system', values='joint').astype(bool)
for x, y in (('A', 'HeASe'), ('B', 'A'), ('C', 'B'), ('B', 'HeASe')):
    p, q = int((w[x] & ~w[y]).sum()), int((~w[x] & w[y]).sum())
    print(f'joint {x} - {y}: {100 * (p - q) / len(w):+.1f} points, McNemar p={binomtest(p, p + q).pvalue:.2g}')
c = res[res.system == 'C']
print('C answered only:', c[c.answered == 1][['combined', 'sus', 'who']].mean().round(1).to_dict())
