"""Nutrition numbers (USDA SR Legacy, per 100 g) for benchmark references that stand in for a different food, and
the prior-review split of the rows only the authors' pipeline gets right. usage: standin_examples.py (repo root)."""
import csv, json, sys
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.argv = ['x']
exec(open(ROOT / 'experiments/paper1/scripts/paper_comparison.py').read().split('# ---- 1. ASA24 ID regimes')[0])
pairs = [  # (what the benchmark input is, what the benchmark reference stands in as an SR record)
 ('Turkey, whole, meat only, cooked, roasted', 'Turkey, ground, raw'),
 ('Pork, cured, ham, whole, separable lean only, roasted', 'Pork, fresh, ground, raw'),
 ('Pork, cured, bacon, cooked, broiled, pan-fried or roasted, reduced sodium', 'Pork, fresh, ground, raw'),
 ('Milk, reduced fat, fluid, 2% milkfat, with added vitamin A and vitamin D', 'Milk, whole, 3.25% milkfat, with added vitamin D'),
 ('Turkey, whole, giblets, cooked, simmered', 'Turkey, ground, raw'),
 ('Chicken, liver, all classes, cooked, simmered', 'Chicken, broiler or fryers, breast, skinless, boneless, meat only, raw'),
 ('Chicken, broilers or fryers, skin only, raw', 'Chicken, broiler or fryers, breast, skinless, boneless, meat only, cooked, braised'),
 ('Potatoes, baked, flesh, without salt', 'Potatoes, boiled, cooked without skin, flesh, without salt'),
 ('Apples, dried, sulfured, uncooked', "Apples, raw, with skin (Includes foods for USDA's Food Distribution Program)"),
 ('Milk, buttermilk, fluid, cultured, lowfat', 'Milk, whole, 3.25% milkfat, with added vitamin D'),
]
rows = [dict(benchmark_input=a, reference_stands_in_as=b, input_nutrition=fmt(facts(a)), stand_in_nutrition=fmt(facts(b))) for a, b in pairs]
with (OUT / 'standin_nutrition_examples.csv').open('w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
for r in rows: print(r['benchmark_input'], '|', r['input_nutrition'], '=>', r['reference_stands_in_as'], '|', r['stand_in_nutrition'])
rev = {}
for ds in ('asa24', 'nhanes'):
    for r in csv.DictReader((ROOT / f'analysis/paper-1-adjudication/{ds}-review.csv').open()):
        rev[ds, r['input'].casefold()] = r['judgment']
C = Counter()
for c in csv.DictReader((OUT / 'nhanes_vs_authors_haiku.csv').open()):
    if c['group'] == 'match_exists' and c['authors_ok'] == 'True' and c['ours_ok'] == 'False':
        C[rev.get(('nhanes', c['input'].casefold()), 'not in prior review')] += 1
print('authors right, we wrong (matchable):', dict(C))
