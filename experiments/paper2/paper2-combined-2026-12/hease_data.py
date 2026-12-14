"""PROTOCOL_hease.md. CPU only."""
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
OLD = OUT.parent / 'paper2-hummus-2026-12-03'
sys.path[:0] = [str(OUT.parent / 'recipe-neighbours-2026-12-02')]
import recipe_neighbours as rn  # noqa: E402

__file__ = str(OLD / 'run.py')
exec((OLD / 'run.py').read_text().split('\nrows = []\n')[0].replace('df.ingredient_food_kg_names', 'df.ingredients'))

sus = 1 - df.sustainability_score.to_numpy(float)
score = 0.7 * sus + 0.3 * who
kinds = np.array([rn.dish_type(t, set(ast.literal_eval(g))) for t, g in zip(df.title.fillna(''), tags)])
SYSTEMS = ('HeASe', 'title + dish', 'weighted')


def candidates(name, q):
    if name == 'HeASe':
        return retrieve('heas6', q)[0]
    if name == 'weighted':
        return retrieve('health_first', q)[0]
    sim = (tit[q] @ tit.T).toarray().ravel()
    order = np.flatnonzero(np.array([rn.same_type(kinds[q], k) for k in kinds]))
    order = order[order != q]
    return order[np.argsort(-sim[order], kind='stable')[:TOP]]


rows = []
for _, rid in queries:
    q = pos[rid]
    for name in SYSTEMS:
        ok = np.array([i for i in candidates(name, q) if who[i] > who[q] and sus[i] >= 1.1 * sus[q] and sus[i] > sus[q] and kcal[i] <= kcal[q] + 100
                       and titles[i] != titles[q] and jaccard(foods[q], foods[i]) < TWIN], int)
        best = ok[np.argsort(-score[ok], kind='stable')]
        for picker, got in (('most similar', ok[:1]), ('highest score top1', best[:1]), ('highest score best10', best[:10])):
            row = dict(recipe_id=rid, system=name, picker=picker, n=len(got))
            if len(got):
                for m, v in (('combined', score), ('who', who), ('sus', sus)):
                    row[m] = (v[got].mean() - v[q]) / v[q] * 100 if v[q] else np.nan
                row.update(ing=np.mean([jaccard(foods[q], foods[i]) for i in got]), title=np.mean((tit[q] @ tit[got].T).toarray()), kcal=np.mean(kcal[got] - kcal[q]))
            rows.append(row)
res = pd.DataFrame(rows)
res.to_csv(OUT / 'hease_data.csv', index=False)
rng = np.random.default_rng(SEED)
for picker in res.picker.unique():
    t = {s: res[(res.picker == picker) & (res.system == s)].set_index('recipe_id') for s in SYSTEMS}
    idx = t['HeASe'].index[np.logical_and.reduce([v.n > 0 for v in t.values()])]
    print(f'\n== {picker}; {len(idx)} queries all answer')
    for s, x in t.items():
        print(f"{s:13} answered {int((x.n > 0).sum())}/300 " + ' '.join(f'{m}={x.loc[idx, m].mean():.2f}' for m in ('combined', 'sus', 'who')) +
              ' ' + ' '.join(f'{m}={x.loc[idx, m].mean():.3f}' for m in ('ing', 'title')) + f" kcal={x.loc[idx, 'kcal'].mean():.0f} combined_median={x.loc[idx, 'combined'].median():.2f}")
    for s in SYSTEMS[1:]:
        d = (t[s].loc[idx, 'combined'] - t['HeASe'].loc[idx, 'combined']).dropna().to_numpy(float)
        m = d[rng.integers(0, len(d), (10000, len(d)))].mean(1)
        print(f'  combined {s} - HeASe {d.mean():+.2f} [{np.percentile(m, 2.5):+.2f}, {np.percentile(m, 97.5):+.2f}]')
