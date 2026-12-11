__file__ = str(__import__('pathlib').Path(__file__).resolve())
import sys; sys.path.insert(0,'experiments/paper1/matching/foodmapper')
sys.argv=['x']
from pathlib import Path
exec(open('experiments/paper1/scripts/paper_comparison.py').read().split('# ---- 1. ASA24 ID regimes')[0])
on={r['input']:r for r in load('asa24','on')}; off={r['input']:r for r in load('asa24','off')}
for k in on:
    a,b=ours(on[k]),ours(off[k])
    if a!=b:
        fi,fa,fb=facts(k),facts(a),facts(b)
        g=lambda x: 'abstain' if x==NO else (f"{abs(x['kcal']-fi['kcal']):.0f}" if x and fi and x['kcal'] is not None and fi['kcal'] is not None else 'n/a')
        print(k[:50],'| on:',a[:30],g(fa) if a!=NO else 'abstain','| off:',b[:30],g(fb),'| gold ok on/off',a.casefold()==on[k]['gold'].casefold(),b.casefold()==on[k]['gold'].casefold())
