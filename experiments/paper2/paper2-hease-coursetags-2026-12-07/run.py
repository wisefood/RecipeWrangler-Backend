"""PROTOCOL.md. CPU only, no model."""
from pathlib import Path
OUT_DIR = Path(__file__).resolve().parent
A = OUT_DIR.parent / 'paper2-combined-2026-12' / 'hease_data.py'
__file__ = str(A)
exec(A.read_text().split('\nrows = []\nfor _, rid')[0])
COURSE = set('main-dish side-dishes desserts soups-stews salads appetizers snacks breakfast breads beverages sauces condiments-etc'.split())
course = [set(ast.literal_eval(g)) & COURSE for g in tags]
rows = []
for name, rid in queries:
    q = pos[rid]
    s = (tit[q] @ tit.T).toarray().ravel()
    def top(mask):
        o = np.flatnonzero(mask)
        o = o[o != q]
        return o[np.argsort(-s[o], kind='stable')][:100]
    current = top(np.ones(len(df), bool) if kinds[q] == 'unknown' else np.array([rn.same_type(kinds[q], k) for k in kinds]))
    new = top(np.array([bool(course[q] & c) for c in course])) if course[q] else current
    for system, c in (('new', new), ('current', current), ('HeASe', retrieve('heas6', q)[0])):
        c = np.asarray(c, int)
        ranked = c[np.argsort(-score[c], kind='stable')]
        for k in (10, 1):
            got = ranked[:k]
            r = dict(set=name, recipe_id=rid, system=system, k=k, answered=int(len(got) > 0), combined=0.0, sus=0.0, who=0.0,
                     query=titles[q], pick=titles[got[0]] if len(got) else '')
            if len(got):
                for m, v in (('combined', score), ('sus', sus), ('who', who)):
                    r[m] = (v[got].mean() - v[q]) / v[q] * 100
                r.update(word=np.mean(s[got] > 0), title=s[got].mean(), course=np.mean([bool(course[q] & course[i]) for i in got]) if course[q] else np.nan)
            rows.append(r)
res = pd.DataFrame(rows)
res.to_csv(OUT_DIR / 'results.csv', index=False)
print('queries with a course tag:', sum(bool(course[pos[i]]) for _, i in queries))
M = ['combined', 'sus', 'who', 'word', 'title', 'course']
rng = np.random.default_rng(20261207)
for k in (10, 1):
    t = res[res.k == k]
    print(f'\n== top {k}')
    print(t.groupby('system', sort=False).agg({'answered': 'sum', **{m: 'mean' for m in M}}).round(3).to_string())
    for x, y in (('new', 'HeASe'), ('current', 'HeASe'), ('new', 'current')):
        a, b = (t[t.system == n].set_index('recipe_id') for n in (x, y))
        out = []
        for m in ('combined', 'sus', 'who'):
            d = (a[m] - b[m]).to_numpy(float)
            bs = d[rng.integers(0, len(d), (10000, len(d)))].mean(1)
            out.append(f'{m} {d.mean():+.2f} [{np.percentile(bs, 2.5):+.2f}, {np.percentile(bs, 97.5):+.2f}]')
        print(f'{x} - {y}: ' + ' | '.join(out))
    if k == 1:
        p = t.pivot(index='query', columns='system', values='pick')
        print('\nexamples')
        for n in ('moussaka #2', 'pasticcio', "kids' calzones", 'greek pasta and beef', 'mushrooms newburg', 'sweet potato boats', 'quick sloppy joes', 'meat madras'):
            if n in p.index: print(f"  {n:24} current: {p.loc[n, 'current']:40} new: {p.loc[n, 'new']:40} HeASe: {p.loc[n, 'HeASe']}")
