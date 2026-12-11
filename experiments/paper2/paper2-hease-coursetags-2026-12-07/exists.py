import json
from pathlib import Path
A = Path(__file__).resolve().parents[1] / 'paper2-combined-2026-12' / 'hease_data.py'
__file__ = str(A)
exec(A.read_text().split('\nrows = []\nfor _, rid')[0])
an = A.parent.parent
raw = [json.loads(x) for f in ('paper2-judge-run-2026-12-04/main_raw.jsonl', 'paper2-hease-coursetags-2026-12-07/judge_raw.jsonl') for x in (an / f).read_text().splitlines()]
first = {(r['query'], r['suggestion']): r['answer'] or {} for r in raw if r['repeat'] == 1}
Q = {int(i) for _, i in queries}
got = {q: [] for q in Q}
for (q, s), a in first.items():
    if q in Q: got[q].append((pos[s], a.get('suitability') or 0))
def share(f): return round(100 * np.mean([any(v >= 3 and f(pos[q], i) for i, v in got[q]) for q in Q]), 1)
print('judged candidates per query, mean', round(np.mean([len(v) for v in got.values()]), 1))
print('at least one acceptable:', share(lambda q, i: True))
print('acceptable and healthier:', share(lambda q, i: who[i] > who[q]))
print('acceptable, healthier and greener:', share(lambda q, i: who[i] > who[q] and sus[i] > sus[q]))
