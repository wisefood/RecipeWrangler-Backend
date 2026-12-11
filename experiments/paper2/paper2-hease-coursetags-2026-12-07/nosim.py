"""Exploratory: fetch without title similarity, HeASe's ranking, their 300. Random fetch averaged over 20 seeds. No calls."""
from pathlib import Path
D = Path(__file__).resolve().parent
A = D.parent / 'paper2-combined-2026-12' / 'hease_data.py'
__file__ = str(A)
exec(A.read_text().split('\nrows = []\nfor _, rid')[0])
COURSE = set('main-dish side-dishes desserts soups-stews salads appetizers snacks breakfast breads beverages sauces condiments-etc'.split())
course = [set(ast.literal_eval(g)) & COURSE for g in tags]
res = {}
for _, rid in queries:
    q = pos[rid]; s = (tit[q] @ tit.T).toarray().ravel()
    mask = np.array([bool(course[q] & c) for c in course]) if course[q] else np.ones(len(df), bool)
    mask[q] = False
    pool = np.flatnonzero(mask)
    sets = {'title 100 (ours)': [pool[np.argsort(-s[pool], kind='stable')][:100]], 'HeASe': [retrieve('heas6', q)[0]], 'whole course': [pool],
            'random 100 of course': [np.random.default_rng(k).choice(pool, 100, replace=False) for k in range(20)]}
    for name, cs in sets.items():
        for k in (10, 1):
            vals = []
            for c in cs:
                got = np.asarray(c, int); got = got[np.argsort(-score[got], kind='stable')][:k]
                vals.append([(v[got].mean() - v[q]) / v[q] * 100 for v in (score, sus, who)] + [s[got].mean(), np.mean(s[got] > 0)])
            res.setdefault((k, name), []).append(np.mean(vals, 0))
for (k, name), v in sorted(res.items(), key=lambda x: -x[0][0]):
    print(f'top {k:2} {name:22}' + 'combined %.1f sus %.1f who %.1f title_sim %.2f shared_word %.2f' % tuple(np.mean(v, 0)))
