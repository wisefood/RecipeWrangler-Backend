import numpy as np, pandas as pd
from scipy.stats import binomtest
from pathlib import Path
D=str(Path(__file__).resolve().parent/'paper2-hease-coursetags-2026-12-07')+'/'
r=pd.read_csv(D+'results.csv'); r=r[r.system.isin(['new','HeASe'])]
j=pd.read_csv(D+'judge_scores.csv')
rng=np.random.default_rng(20261207)
tagged=set(r[(r.system=='new')&r.course.notna()].recipe_id)
groups={'all':set(r.recipe_id),**{s:set(g.recipe_id) for s,g in r.groupby('set')},'with course tag':tagged,'no course tag':set(r.recipe_id)-tagged}
for name,ids in groups.items():
    print(f'\n== {name} (n={len(ids)})')
    for k in (10,1):
        t=r[(r.k==k)&r.recipe_id.isin(ids)]
        a,b=(t[t.system==s].set_index('recipe_id') for s in ('new','HeASe'))
        for m in ('combined','sus','who'):
            d=(a[m]-b[m]).to_numpy(float); bs=d[rng.integers(0,len(d),(10000,len(d)))].mean(1)
            print(f' top{k:<2} {m:8} ours {a[m].mean():6.1f} HeASe {b[m].mean():6.1f} diff {d.mean():+6.1f} [{np.percentile(bs,2.5):+.1f}, {np.percentile(bs,97.5):+.1f}]')
    w=j[j['query'].isin(ids)]
    for m in ('suit3','same_kind'):
        p=w.pivot(index='query',columns='system',values=m)
        x,y=int((p['new']&~p['HeASe']).sum()),int((~p['new']&p['HeASe']).sum())
        print(f" judge {m:9} ours {100*p['new'].mean():.1f} HeASe {100*p['HeASe'].mean():.1f} p={binomtest(x,x+y).pvalue:.2g}")
print('\nno shared title word, top 1 / queries:')
t=r[r.k==1]; print((t.word==0).groupby(t.system).agg(['sum','size']))
z=t[(t.system=='new')&(t.word==0)]
print(z.pick.value_counts().head(5))
m=z.merge(j[j.system=='new'],left_on='recipe_id',right_on='query',suffixes=('','_j'))
print('ours, no shared word: acceptable', m.suit3.sum(), 'of', len(m))
