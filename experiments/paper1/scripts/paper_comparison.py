"""Paper 1 step 1: ours (final, gate on) vs the authors' saved predictions, ID regimes, and nutrition-driven denial examples.
usage: paper_comparison.py  (repo root). Writes experiments/paper1/results/comparison/*.csv and prints a summary."""
import csv, json, os, re, sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'experiments/paper1/matching/foodmapper'))
import run_production_path as rp

TAG = os.environ.get('SWEEP_TAG', '')
OUT = ROOT / f'experiments/paper1/results/comparison{TAG}'; OUT.mkdir(parents=True, exist_ok=True)
AUTH = ROOT / 'experiments/paper1/matching/data/raw/usda-food-mapping/Claude_API_experiments/hybrid_topK_to_Claude'
NO = 'NO MATCH'; ck = lambda s: ' '.join(s.replace('"', '').casefold().split())
load = lambda ds, arm='on': list(csv.DictReader((ROOT / f'experiments/paper1/results/final_gate_{arm}{TAG}/{ds}.csv').open()))
ours = lambda r: r['final_pred']
def write(name, rows):
    if rows:
        with (OUT / name).open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
S = {}

# ---- SR nutrients (per 100 g) by description, for nutrition-impact numbers
sr = ROOT / 'data/nutrition/composition_tables/usda/raw'
desc = {}
for rec in csv.reader((sr / 'FOOD_DES.txt').open(encoding='latin-1'), delimiter='^', quotechar='~'):
    desc[ck(rec[2])] = rec[0]
nut = defaultdict(dict)
for rec in csv.reader((sr / 'NUT_DATA.txt').open(encoding='latin-1'), delimiter='^', quotechar='~'):
    if rec[1] in {'208', '204', '203', '307'}:
        nut[rec[0]][rec[1]] = float(rec[2])
def facts(label):
    n = nut.get(desc.get(ck(label), ''), None)
    return None if not n else {'kcal': n.get('208'), 'fat_g': n.get('204'), 'protein_g': n.get('203'), 'sodium_mg': n.get('307')}
def fmt(f):
    if not f: return 'n/a'
    g = lambda k, d: 'n/a' if f.get(k) is None else f'{f[k]:.{d}f}'
    return f"{g('kcal', 0)} kcal, {g('fat_g', 1)} g fat, {g('protein_g', 1)} g protein, {g('sodium_mg', 0)} mg Na"

# ---- 1. ASA24 ID regimes
D = rp.ASA
tsv = lambda n: list(csv.DictReader((D / n).open(encoding='utf-8-sig'), delimiter='\t'))
by_id = defaultdict(list)
for r in tsv('target_desc_fooDB.txt'): by_id[r['target_id']].append(r['target_desc'].strip())
gt = {r['input_desc'].strip(): r['input_id'] for r in tsv('groundtruth_ASA24toFooDB.txt')}
asa = load('asa24'); rows_out = []; T = Counter()
for r in asa:
    pool = by_id.get(gt[r['input']], []); tier = 'no_id_match' if not pool else '1to1' if len(pool) == 1 else '1toMany'
    text = ours(r)
    pick = pool[0] if tier == '1to1' else (text if text in pool else (rp.det_select(r['input'], pool) or pool[0])) if tier == '1toMany' else text
    ok = lambda p: p.casefold() == r['gold'].casefold()
    T[tier, 'rows'] += 1; T[tier, 'text_only'] += ok(text); T[tier, 'id_first'] += ok(pick)
    rows_out.append(dict(input=r['input'], gold=r['gold'], tier=tier, text_only=text, id_first=pick, text_ok=ok(text), id_ok=ok(pick)))
write('asa24_id_regimes.csv', rows_out)
S['asa24_id_regimes'] = {t: {k: T[t, k] for k in ('rows', 'text_only', 'id_first')} for t in ('1to1', '1toMany', 'no_id_match')}
S['asa24_id_regimes']['total'] = {k: sum(T[t, k] for t in ('1to1', '1toMany', 'no_id_match')) for k in ('rows', 'text_only', 'id_first')}
S['asa24_authors'] = {'overall_correct': 1087, 'no_id_correct': 73, 'no_id_rows': 170, 'source': 'results/chk_complete_ASA24toFooDBstdout.txt, sonnet_k5 stdout'}

# ---- 2. NHANES vs authors (Haiku headline, Sonnet)
nh = {ck(r['input']): r for r in load('nhanes')}
for model, fname in (('haiku', 'chk_hybrid_haiku2_NHANESexp4_predictions_merged.csv'), ('sonnet', 'chk_hybrid_sonnet_NHANESexp4_predictions_merged.csv')):
    theirs = list(csv.DictReader((AUTH / 'NHANES-to-DFG2/results' / fname).open(encoding='utf-8-sig')))
    C = Counter(); cmp = []
    for t in theirs:
        r = nh.get(ck(t['input_desc']))
        if not r: C['unmatched_input'] += 1; continue
        g = r['gold']; label = r['label'] == '1'
        tp = (t['match_claude'] or NO).strip() or NO
        their_ok = int(t['is_match']) == 1; our_ok = ours(r).casefold() == g.casefold()
        grp = 'match_exists' if label else 'no_match_row'
        C[grp, 'rows'] += 1; C[grp, 'theirs'] += their_ok; C[grp, 'ours'] += our_ok
        C[grp, 'both'] += their_ok and our_ok; C[grp, 'only_ours'] += our_ok and not their_ok; C[grp, 'only_theirs'] += their_ok and not our_ok
        cmp.append(dict(input=r['input'], gold=g, group=grp, authors_pick=tp, our_pick=ours(r), authors_ok=their_ok, ours_ok=our_ok))
    write(f'nhanes_vs_authors_{model}.csv', cmp)
    S[f'nhanes_vs_{model}'] = {f'{k[0]}.{k[1]}' if isinstance(k, tuple) else k: v for k, v in C.items()}
    S[f'nhanes_vs_{model}']['overall'] = {'theirs': sum(C[g, 'theirs'] for g in ('match_exists', 'no_match_row')), 'ours': sum(C[g, 'ours'] for g in ('match_exists', 'no_match_row'))}

# ---- 3. denial examples where the benchmark credits a nutritionally different food
rev = {}
for ds in ('asa24', 'nhanes'):
    for r in csv.DictReader((ROOT / f'analysis/paper-1-adjudication/{ds}-review.csv').open()):
        rev[ds, r['input'].casefold()] = r['judgment']
den = []
for r in asa:
    g, p = r['gold'], ours(r)
    if p.casefold() == g.casefold(): continue
    fi, fg, fp = facts(r['input']), facts(g), facts(p)
    if fi and fg and fi['kcal'] is not None and fg['kcal'] is not None:
        d = abs(fg['kcal'] - fi['kcal'])
        den.append(dict(dataset='asa24', input=r['input'], benchmark_target=g, our_pick=p, input_nutrition=fmt(fi), target_nutrition=fmt(fg), our_pick_nutrition=fmt(fp),
                        kcal_gap_input_vs_target=round(d), prior_review=rev.get(('asa24', r['input'].casefold()), '')))
den.sort(key=lambda x: -x['kcal_gap_input_vs_target']); write('asa24_benchmark_target_nutritionally_different.csv', den)
S['asa24_misses_with_nutrients'] = len(den)
S['asa24_misses_target_kcal_gap_ge_50'] = sum(x['kcal_gap_input_vs_target'] >= 50 for x in den)
S['asa24_misses_target_kcal_gap_ge_100'] = sum(x['kcal_gap_input_vs_target'] >= 100 for x in den)
# NHANES rows where the authors accepted a food for a benchmark no-match row and we abstained
hk = [c for c in csv.DictReader((OUT / 'nhanes_vs_authors_haiku.csv').open()) if c['group'] == 'no_match_row' and c['authors_ok'] == 'False' and c['ours_ok'] == 'True']
for c in hk: c['input_nutrition'] = fmt(facts(c['input']))
write('nhanes_no_match_rows_authors_accept_we_abstain.csv', hk)
S['nhanes_no_match_rows_authors_accept_we_abstain'] = len(hk)
(OUT / 'summary.json').write_text(json.dumps(S, indent=1)); print(json.dumps(S, indent=1))
