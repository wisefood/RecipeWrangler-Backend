"""Paper 2: health-first vs HeASe retrieval on HeASe's catalogue and queries. Protocol: HYPOTHESIS.md. CPU only."""
import ast
import csv
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfTransformer, TfidfVectorizer
from sklearn.preprocessing import normalize

HERE = Path(__file__).parent
DATA = HERE / 'data'
SETS = {'low_sustainability': 'sustainability_label_2_recipes', 'medium_sustainability': 'sustainability_label_1_recipes', 'high_health': 'high_who_score_recipes'}
DROP = {'salt', 'sea salt', 'water', 'ice', 'boiling water', 'cold water', 'warm water'}
ACCEPTABLE = set('appetizers main-dish side-dishes drinks beverages fruits desserts breakfast pasta-rice-and-grains rice pasta pizza breads meat fish seafood beef chicken vegetarian'.split())
N6 = ['calories [cal]', 'totalFat [g]', 'sodium [mg]', 'dietaryFiber [g]', 'sugars [g]', 'protein [g]']
N8 = N6 + ['saturatedFat [g]', 'cholesterol [mg]']
TOP, TWIN, SEED, SYSTEMS = 100, 0.7, 20261203, ('health_first', 'heas6', 'heas8')

df = pd.read_csv(DATA / 'final_recipes_set.csv').drop_duplicates('title')
df = df[df.tags.notna() & (df.tags != '[]')].reset_index(drop=True)
ids, who, kcal = df.recipe_id.to_numpy(), df.who_score.to_numpy(float), df['calories [cal]'].to_numpy(float)
titles = df.title.fillna('').str.lower().to_numpy()
pos = {i: n for n, i in enumerate(ids)}

foods = [set() if pd.isna(x) else {str(v).lower().strip() for v in ast.literal_eval(re.sub(r"(?<=[\[ ])nan(?=[,\]])", "''", x))} - DROP - {''} for x in df.ingredient_food_kg_names]
ing = TfidfTransformer().fit_transform(DictVectorizer().fit_transform([{f: 1 / len(s) for f in s} for s in foods]))
p, c, f = (df[k].to_numpy(float) for k in ('protein [g]', 'totalCarbohydrate [g]', 'totalFat [g]'))
energy = 4 * p + 4 * c + 9 * f
energy[energy == 0] = 1
size = df['servingSize [g]'].to_numpy(float)
density = np.full(len(df), np.nan)
density[size > 0] = np.log1p(kcal[size > 0] / size[size > 0] * 100)
x = np.column_stack([4 * p / energy, 4 * c / energy, 9 * f / energy, density])
x = (x - np.nanmean(x, 0)) / (np.nanstd(x, 0) + 1e-9)
nut = normalize(np.nan_to_num(x))
tit = TfidfVectorizer(stop_words='english', token_pattern=r'[a-zà-ÿ]{3,}').fit_transform(df.title.fillna(''))


def heas_vectors(names):
    v = df[names].to_numpy(float)
    return normalize((v - v.mean(0)) / v.std(0))


vec = {'heas6': heas_vectors(N6), 'heas8': heas_vectors(N8)}
tags, cache = df.tags.astype(str).tolist(), {}


def has(tag):
    if tag not in cache:
        cache[tag] = np.array([tag in s for s in tags])
    return cache[tag]


def retrieve(system, q):
    """(top-100 indices, similarity over the catalogue)."""
    if system == 'health_first':
        sim = 0.5 * (ing[q] @ ing.T).toarray().ravel() + 0.3 * np.clip(nut @ nut[q], 0, 1) + 0.2 * (tit[q] @ tit.T).toarray().ravel()
        keep = np.arange(len(df))
    else:
        sim = vec[system] @ vec[system][q]
        wanted = [t for t in ast.literal_eval(tags[q]) if t in ACCEPTABLE]
        keep = np.flatnonzero(np.logical_or.reduce([has(t) for t in wanted])) if wanted else np.array([], int)
    keep = keep[keep != q]
    return keep[np.argsort(-sim[keep], kind='stable')[:TOP]], sim


def jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 0.0


def eligible(q, top, sim):
    ok = [i for i in top if who[i] > who[q] and titles[i] != titles[q] and jaccard(foods[q], foods[i]) < TWIN]
    return sorted(ok, key=lambda i: (-who[i], -sim[i]))


queries = [(name, r['recipe_id']) for name, f in SETS.items() for r in json.loads((DATA / f'{f}.json').read_text())]
released = {r['recipe_id']: {s[0] for s in r['similar_recipes']} for r in json.loads((DATA / 'experiment_results.json').read_text())
            if r['k'] == 100 and not r['match_all_tags'] and len(r['nutrients'].split(',')) == 6}
same = sum(set(ids[retrieve('heas6', pos[i])[0]].tolist()) == released[i] for _, i in queries)
print(f'baseline check: {same}/{len(queries)} top-100 sets equal to released', flush=True)
assert same == len(queries) == 300

rows = []
for name, rid in queries:
    q = pos[rid]
    for system in SYSTEMS:
        top, sim = retrieve(system, q)
        ranked = eligible(q, top, sim)
        for k in (1, 10):
            got = ranked[:k]
            row = dict(set=name, recipe_id=rid, has_names=int(bool(foods[q])), system=system, k=k, answered=int(bool(got)), gain=0.0,
                       pool_increment=(who[top].mean() - who[q]) / who[q] * 100 if len(top) and who[q] else np.nan)
            if got:
                row.update(top1_id=ids[got[0]], gain=np.mean(who[got] - who[q]), increment=np.mean(who[got] - who[q]) / who[q] * 100 if who[q] else np.nan,
                           ing=np.mean([jaccard(foods[q], foods[i]) for i in got]), title=np.mean((tit[q] @ tit[got].T).toarray()),
                           kcal=np.mean(kcal[got] - kcal[q]))
            rows.append(row)
res = pd.DataFrame(rows)
res.to_csv(HERE / 'results.csv', index=False, quoting=csv.QUOTE_MINIMAL)


def ci(d):
    d = np.asarray(d, float)
    d = d[~np.isnan(d)]
    means = d[np.random.default_rng(SEED).integers(0, len(d), (10000, len(d)))].mean(1)
    return f'{d.mean():+.4f} [{np.percentile(means, 2.5):+.4f}, {np.percentile(means, 97.5):+.4f}]'


def compare(sel, other, column, k, matched=True):
    a = sel[(sel.system == 'health_first') & (sel.k == k)].set_index('recipe_id')
    b = sel[(sel.system == other) & (sel.k == k)].set_index('recipe_id')
    idx = a.index[(a.answered == 1) & (b.loc[a.index].answered == 1)] if matched else a.index
    u, v = a.loc[idx, column], b.loc[idx, column]
    return f'| {column} | {len(idx)} | {u.mean():.4f} | {v.mean():.4f} | {ci(u - v)} |'


out = ['# HUMMUS results', f'Baseline check: {same}/300 top-100 sets equal to released.']
head = '| measure | queries | health-first | baseline | difference [95%] |\n|---|---|---|---|---|'
blocks = [('Pooled', res), *[(n, res[res['set'] == n]) for n in SETS], ('Queries with ingredient names', res[res.has_names == 1])]
for other in ('heas6', 'heas8'):
    for label, sel in blocks:
        for k in (1, 10):
            out += [f'\n## {label}, k={k}, baseline {other}\n', head] + [compare(sel, other, m, k) for m in ('gain', 'increment', 'ing', 'title', 'kcal')]
            out += [compare(sel, other, 'gain', k, matched=False) + ' (no answer = 0)']
        out += [compare(sel, other, 'pool_increment', 1, matched=False) + ' (all 100 neighbours, %)']
out += ['\n## Coverage (k=1, of 300)\n', *[f'- {s}: {int(res[(res.system == s) & (res.k == 1)].answered.sum())}' for s in SYSTEMS]]
a, b = (res[(res.system == s) & (res.k == 1)].set_index('recipe_id') for s in ('health_first', 'heas6'))
d = (a.gain - b.gain)[(a.answered == 1) & (b.answered == 1)]
out += [f'\nPer query, pooled k=1 against heas6: better {(d > 1e-12).sum()}, tied {(d.abs() <= 1e-12).sum()}, worse {(d < -1e-12).sum()}.']
(HERE / 'results.md').write_text('\n'.join(out) + '\n')
