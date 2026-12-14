"""C with title words first against HeASe and C (course tag first). Share of 300. No calls."""
import json
from pathlib import Path
import pandas as pd
from scipy.stats import binomtest
LD = Path(__file__).resolve().parent
CT = LD.parent / 'paper2-hease-coursetags-2026-12-07'
read = lambda p: [json.loads(x) for x in p.read_text().splitlines()]
new = read(LD / 'judge_titlefirst_raw.jsonl')
raw = read(LD.parent / 'paper2-judge-run-2026-12-04/main_raw.jsonl') + read(CT / 'judge_raw.jsonl') + read(LD / 'judge_raw.jsonl') + new
first = {(r['query'], r['suggestion']): r['answer'] for r in raw if r['repeat'] == 1 and r['answer']}
links = [x for f in (CT / 'judge_links.json', LD / 'judge_links.json', LD / 'judge_titlefirst_links.json') for x in json.loads(f.read_text())]
t = pd.DataFrame(links).query("system in ['HeASe', 'C', 'C titlefirst']")
queries = pd.read_csv(LD / 'results_titlefirst.csv').recipe_id
for m, f in (('acceptable', lambda a: (a.get('suitability') or 0) >= 3), ('same_kind', lambda a: a.get('same_kind') == 'yes')):
    w = t.assign(v=[f(first.get((x.query, x.suggestion), {})) for x in t.itertuples()]).pivot(index='query', columns='system', values='v').reindex(queries).eq(True)
    print(m, (100 * w.mean()).round(1).to_dict())
    for y in ('HeASe', 'C'):
        p, q = int((w['C titlefirst'] & ~w[y]).sum()), int((~w['C titlefirst'] & w[y]).sum())
        print(f'  titlefirst - {y}: {100 * (p - q) / 300:+.1f} points, McNemar p={binomtest(p, p + q).pvalue:.2g}')
rep = [(r['answer'], first[(r['query'], r['suggestion'])]) for r in new if r['repeat'] == 2 and r['answer']]
print(f"repeats {len(rep)}: within 1 {sum(abs(a['suitability'] - b['suitability']) <= 1 for a, b in rep)}, same side of 3+ {sum((a['suitability'] >= 3) == (b['suitability'] >= 3) for a, b in rep)}")
