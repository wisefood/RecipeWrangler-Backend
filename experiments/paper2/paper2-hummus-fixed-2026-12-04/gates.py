"""PROTOCOL.md, title-gate section. CPU only."""
import sys
from pathlib import Path

HERE_G = Path(__file__).resolve().parent
OLD = HERE_G.parent / 'paper2-hummus-2026-12-03'
sys.path[:0] = [str(HERE_G.parent / 'recipe-neighbours-2026-12-02')]
import recipe_neighbours as rn  # noqa: E402

__file__ = str(OLD / 'run.py')
exec((OLD / 'run.py').read_text().split('\nrows = []\n')[0].replace('df.ingredient_food_kg_names', 'df.ingredients'))

score = 0.7 * (1 - df.sustainability_score.to_numpy(float)) + 0.3 * who
sus = 1 - df.sustainability_score.to_numpy(float)
kinds = np.array([rn.dish_type(t, set(ast.literal_eval(g))) for t, g in zip(df.title.fillna(''), tags)])
NAMES = ['HeASe', 'ours', 'title only', 'title + dish']


def candidates(name, q):
    if name == 'HeASe':
        return retrieve('heas6', q)
    if name == 'ours':
        return retrieve('health_first', q)
    sim = (tit[q] @ tit.T).toarray().ravel()
    keep = np.ones(len(df), bool)
    if name == 'title + dish':
        keep = np.array([rn.same_type(kinds[q], k) for k in kinds])
    order = np.flatnonzero(keep)
    order = order[order != q]
    return order[np.argsort(-sim[order], kind='stable')[:TOP]], sim


rows = []
for _, rid in queries:
    q = pos[rid]
    for name in NAMES:
        top, sim = candidates(name, q)
        for ranking, got in (('0.7/0.3', top[np.argsort(-score[top], kind='stable')][:10]), ('health', np.array(eligible(q, top, sim)[:1], int))):
            row = dict(recipe_id=rid, system=name, ranking=ranking, n=len(got), query_type=kinds[q])
            if len(got):
                for m, v in (('combined', score), ('who', who), ('sus', sus)):
                    row[m] = (v[got].mean() - v[q]) / v[q] * 100 if v[q] else np.nan
                row.update(gain=who[got].mean() - who[q], ing=np.mean([jaccard(foods[q], foods[i]) for i in got]), title=np.mean((tit[q] @ tit[got].T).toarray()),
                           same_dish=np.mean([rn.same_type(kinds[q], kinds[i]) for i in got]), top1_title=df.title[got[0]], query_title=df.title[q])
            rows.append(row)
res = pd.DataFrame(rows)
res.to_csv(HERE_G / 'gates.csv', index=False)

# systems already run must come out as in tags.csv
key = ['recipe_id', 'system', 'ranking']
old = pd.read_csv(HERE_G / 'tags.csv').set_index(key)
new = res[res.system.isin(['HeASe', 'ours', 'title only'])].set_index(key)
for column in ('n', 'gain', 'who', 'ing', 'title'):
    assert np.allclose(new[column].astype(float), old.loc[new.index, column].astype(float), equal_nan=True), column


def ci(d):
    d = np.asarray(d, float)
    d = d[~np.isnan(d)]
    means = d[np.random.default_rng(SEED).integers(0, len(d), (10000, len(d)))].mean(1)
    return f'{d.mean():+.4f} [{np.percentile(means, 2.5):+.4f}, {np.percentile(means, 97.5):+.4f}]'


for ranking, cols in (('0.7/0.3', ['combined', 'who', 'sus', 'ing', 'title']), ('health', ['gain', 'who', 'ing', 'title'])):
    t = {s: res[(res.ranking == ranking) & (res.system == s)].set_index('recipe_id') for s in NAMES}
    idx = t['HeASe'].index[np.logical_and.reduce([v.n > 0 for v in t.values()])]
    print(f'\n== {ranking} ranking; {len(idx)} queries all answer')
    for s, x in t.items():
        known = x[(x.query_type != 'unknown') & (x.n > 0)]
        print(f"{s:13} answered {int((x.n > 0).sum())} " + ' '.join(f'{c}={x.loc[idx, c].mean():.4f}' for c in cols)
              + f' same_dish={known.same_dish.mean():.3f} (n={len(known)}) gain_all300={x.gain.fillna(0).mean():.4f}')
    for s in ('title + dish',):
        for other in ('HeASe', 'title only'):
            print(f'{s} - {other}: ' + '; '.join(f'{c} {ci(t[s].loc[idx, c] - t[other].loc[idx, c])}' for c in cols[:3]))
            print(f'   gain over all 300: {ci(t[s].gain.fillna(0) - t[other].gain.fillna(0))}')
print('\nunknown-type queries:', int((res[(res.system == "HeASe") & (res.ranking == "health")].query_type == 'unknown').sum()))
