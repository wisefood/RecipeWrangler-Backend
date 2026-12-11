"""2x2: ID rule (off = text only, on = ID first) x nutrition gate (on, off), with nutrient error against what the input says.
Nutrient error = |kcal(picked food) - kcal(input food)| per 100 g, USDA SR Legacy, over answered rows where both sides have an SR record
(the input is what the recipe line states, so it is the reference for the nutrient value, not the benchmark target).
usage: two_by_two.py (repo root)"""
import csv, json, sys
from collections import defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.argv = ['x']
exec(open(ROOT / 'experiments/paper1/scripts/paper_comparison.py').read().split('# ---- 1. ASA24 ID regimes')[0])
D = rp.ASA
tsv = lambda n: list(csv.DictReader((D / n).open(encoding='utf-8-sig'), delimiter='\t'))
by_id = defaultdict(list)
for r in tsv('target_desc_fooDB.txt'): by_id[r['target_id']].append(r['target_desc'].strip())
gt = {r['input_desc'].strip(): r['input_id'] for r in tsv('groundtruth_ASA24toFooDB.txt')}
def picks(r, id_first):
    text = ours(r)
    if not id_first: return text
    pool = by_id.get(gt[r['input']], [])
    if not pool: return text
    if len(pool) == 1: return pool[0]
    return text if text in pool else (rp.det_select(r['input'], pool) or pool[0])
def nutrient_error(rows, ds, pick_of):
    gaps, fat = [], []
    answered = 0
    for r in rows:
        p = pick_of(r)
        if p == NO: continue
        answered += 1
        fi, fp = facts(r['input']), facts(p)
        if fi and fp and fi['kcal'] is not None and fp['kcal'] is not None:
            gaps.append(abs(fp['kcal'] - fi['kcal']))
            if fi['fat_g'] is not None and fp['fat_g'] is not None: fat.append(abs(fp['fat_g'] - fi['fat_g']))
    return {'answered': answered, 'with_sr_both_sides': len(gaps), 'mean_abs_kcal_gap': round(sum(gaps) / len(gaps), 1) if gaps else None,
            'mean_abs_fat_gap_g': round(sum(fat) / len(fat), 2) if fat else None,
            'picks_gap_ge_50kcal': sum(g >= 50 for g in gaps), 'picks_gap_ge_100kcal': sum(g >= 100 for g in gaps)}
R = {}
for gate in ('on', 'off'):
    a = load('asa24', gate)
    for idf in (False, True):
        ok = sum(picks(r, idf).casefold() == r['gold'].casefold() for r in a)
        R[f'asa24|id_{"on" if idf else "off"}|gate_{gate}'] = {'rows': len(a), 'correct': ok, **nutrient_error(a, 'asa24', lambda r, idf=idf: picks(r, idf))}
    n = load('nhanes', gate)
    ok = sum(ours(r).casefold() == r['gold'].casefold() for r in n)
    R[f'nhanes|id_not_applicable|gate_{gate}'] = {'rows': len(n), 'correct': ok,
        'food_correct': sum(ours(r).casefold() == r['gold'].casefold() for r in n if r['gold'] != NO),
        'abstention_correct': sum(ours(r) == NO and r['gold'] == NO for r in n), **nutrient_error(n, 'nhanes', ours)}
(OUT / 'two_by_two.json').write_text(json.dumps(R, indent=1))
for k, v in R.items(): print(k, v)
