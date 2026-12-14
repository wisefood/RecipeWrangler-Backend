"""Paired gate on/off report. usage: report.py > report.txt"""
import csv, glob
from collections import Counter
NO = 'NO MATCH'
rev = {}
for ds in ('asa24', 'nhanes'):
    for r in csv.DictReader(open(f'analysis/paper-1-adjudication/{ds}-review.csv')):
        rev[ds, r['input'].casefold()] = r['judgment']
def load(arm, ds):
    return list(csv.DictReader(open(f'experiments/paper1/results/final_gate_{arm}/{ds}.csv')))
pred = lambda r: r['final_pred']
ok = lambda r, p: p.casefold() == r['gold'].casefold()
for ds in ('asa24', 'nhanes'):
    on, off = load('on', ds), load('off', ds)
    assert [r['input'] for r in on] == [r['input'] for r in off]
    n = len(on); S = Counter()
    for a, b in zip(on, off):
        g = 'abst' if a['gold'] == NO else 'food'
        S['tot', g] += 1
        for arm, r in (('on', a), ('off', b)):
            S[arm, g] += ok(r, pred(r))
            S[arm, 'typed_before'] += ok(r, r['pred_before_typed']) if r.get('typed_beverage') else ok(r, pred(r))
    print(f'\n=== {ds} n={n}  food={S["tot","food"]} abst={S["tot","abst"]}')
    for arm in ('on', 'off'):
        print(f'{arm:4} overall {S[arm,"food"]+S[arm,"abst"]} ({(S[arm,"food"]+S[arm,"abst"])/n:.1%}) food {S[arm,"food"]} abst {S[arm,"abst"]}  | without typed-beverage override: {S[arm,"typed_before"]}')
    cat = Counter(); lines = {}
    for a, b in zip(on, off):
        x, y = pred(a), pred(b)
        if x == y: continue
        if ok(a, x) and not ok(b, y): k = 'regression'
        elif ok(b, y) and not ok(a, x): k = 'recovery'
        elif x == NO: k = 'abstain->wrong pick' if True else ''
        elif y == NO: k = 'wrong pick->abstain'
        else: k = 'wrong->different wrong'
        cat[k] += 1
        j = rev.get((ds, a['input'].casefold()), '')
        lines.setdefault(k, []).append(f'  {a["input"]} | on={x} | off={y} | gold={a["gold"]} | vetoes={b["pred_nutrition_vetoes"]} | prior review: {j}')
    print('changed picks:', sum(cat.values()), dict(cat))
    for k, v in lines.items():
        print(f'-- {k} ({len(v)})'); print('\n'.join(v))
    # eligibility
    for arm, rows in (('on', on), ('off', off)):
        miss = [r for r in rows if not ok(r, pred(r)) and r['gold'] != NO]
        c = Counter('eligible_lost' if r['gold_in_gate_passed'] == 'True' else
                    ('gold_nutrition_vetoed' if r['gold_nutrition_vetoes'] else
                     ('gold_blocked_other' if r['gold_blocked'] == 'True' else 'gold_not_in_pool')) for r in miss)
        print(arm, 'target misses', len(miss), dict(c))
    off_by = {r['input']: r for r in off}
    veto = [r for r in on if r['gold'] != NO and not ok(r, pred(r)) and r['gold_nutrition_vetoes']]
    print('on-arm misses where gold carries a nutrition veto:', len(veto), '| recovered by off:', sum(ok(off_by[r['input']], pred(off_by[r['input']])) for r in veto), '| rules:', dict(Counter(x for r in veto for x in r['gold_nutrition_vetoes'].split(';'))))
    for r in veto:
        o = off_by[r['input']]
        print(f'  veto-blocked gold: {r["input"]} | gold={r["gold"]} [{r["gold_nutrition_vetoes"]}] | on={pred(r)} | off={pred(o)} | prior review: {rev.get((ds, r["input"].casefold()), "")}')

print('\n##### EXTRA')
for ds in ('asa24', 'nhanes'):
    on, off = load('on', ds), load('off', ds)
    print(f'\n=== {ds} typed beverages (before typed override | on | off | gold)')
    for a, b in zip(on, off):
        if a.get('typed_beverage') == 'True':
            print(f'  {a["input"]} | before={a["pred_before_typed"]} | on={pred(a)} | off={pred(b)} | gold={a["gold"]}')
    ch = [(a, b) for a, b in zip(on, off) if pred(a) != pred(b) and ok(b, pred(b)) and not ok(a, pred(a))]
    print('recoveries by prior review:', dict(Counter(rev.get((ds, a['input'].casefold()), 'not reviewed') for a, b in ch)))
    lost = [r for r in off if r['gold'] != NO and not ok(r, pred(r)) and r['gold_in_gate_passed'] == 'True']
    print('off arm eligible-but-lost:', len(lost), '| abstained', sum(pred(r) == NO for r in lost), '| wrong pick', sum(pred(r) != NO for r in lost))
    print('  abstain reasons:', dict(Counter(r['reason'] for r in lost if pred(r) == NO).most_common(6)))
    print('  prior review:', dict(Counter(rev.get((ds, r['input'].casefold()), 'not reviewed') for r in lost)))
    clear = [r for r in lost if rev.get((ds, r['input'].casefold())) == 'Clear match missed']
    for r in clear: print(f'  CLEAR eligible-lost: {r["input"]} | gold={r["gold"]} | pred={pred(r)} | {r["reason"]}')
