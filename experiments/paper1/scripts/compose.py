"""Compose the final Paper 1 predictions from the frozen runner output plus the deterministic saved-output replays.
usage: compose.py on|off   (run from the repo root). Writes experiments/paper1/results/final_gate_<arm>/<dataset>.csv
Stages recorded per row in `stage`: runner | alias | packing | verified_product | usda_lineage.
No model calls, no benchmark IDs read."""
import csv, json, os, sys
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'experiments/paper1/matching/foodmapper'))
sys.path.insert(0, str(ROOT / 'experiments/paper1/scripts'))
import replay_packing_and_aliases as rp
import usda_lineage_lib as lin
from recipe_wrangler.matching.runtime import build_annotator

arm = sys.argv[1]
STEM = 'predictions_half{h}_top25_precut_specific_source_variants_typedbev' + ('_gateoff' if arm == 'off' else '')
ABSTAIN = rp.ABSTAIN
concepts = defaultdict(set)
for entry in json.load((ROOT / 'src/recipe_wrangler/utils/data/dietary_ingredients.json').open())['entries']:
    for name in entry['names']:
        concepts[rp.key(name)].add(entry['id'])
annotate = lru_cache(maxsize=256)(build_annotator().annotate)
source_index, catalogue = lin.source_codes(), lin.catalogue_by_code()
verified = {lin.key(a): b for record in json.load((lin.RESULTS / 'verified-products.json').open()) for a, b in [record['names']]}
reviewed = lin.reviewed_revisions()
summary = {}
for dataset, loader in (('asa24', rp.runner.load_asa), ('nhanes', rp.runner.nh.load_benchmark)):
    by_concept = defaultdict(list)
    for label in loader()[0]:
        for concept in concepts[rp.key(label)]:
            by_concept[concept].append(label)
    out = ROOT / f'experiments/paper1/results/final_gate_{arm}{os.environ.get("SWEEP_TAG", "")}'
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for half in (0, 1):
        folder = ROOT / f'experiments/paper1/results/frozen_gate_{arm}{os.environ.get("SWEEP_TAG", "")}/{dataset}'
        path = folder / f'{STEM.format(h=half)}_vetoabstain.csv'
        if not path.exists(): path = folder / f'{STEM.format(h=half)}.csv'
        with path.open() as stream:
            for row in csv.DictReader(stream):
                source, gold = row['input'], row['gold']
                runner_pred = row['pred_guarded_embedding'] or row['pred']
                final, stage = runner_pred, 'runner'
                if row['exact_label'] != 'True':
                    pick = rp.alias_choice(source, final, concepts, by_concept, annotate)
                    if pick: final, stage = pick, 'alias'
                    elif final == ABSTAIN:
                        pick = rp.packing_choice(source, row['parsed_name'], row['embed_top1'], annotate)
                        if pick: final, stage = pick, 'packing'
                if dataset == 'asa24':
                    if lin.key(source) in verified:
                        final, stage = verified[lin.key(source)], 'verified_product'
                    ids = source_index.get(lin.key(source), set())
                    if row['exact_label'] != 'True' and len(ids) == 1:
                        code = next(iter(ids)); options = catalogue.get(code, set())
                        if len(options) == 1:
                            candidate = next(iter(options))
                            if lin.allowed_revision(source, candidate) or lin.reviewed_agreement(reviewed, code, source, candidate):
                                if candidate != final: final, stage = candidate, 'usda_lineage'
                row.update(runner_pred=runner_pred, final_pred=final, stage=stage)
                rows.append(row)
    with (out / f'{dataset}.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader(); w.writerows(rows)
    ok = lambda r, k: r[k].casefold() == r['gold'].casefold()
    s = {'rows': len(rows), 'runner_correct': sum(ok(r, 'runner_pred') for r in rows), 'final_correct': sum(ok(r, 'final_pred') for r in rows),
         'stage_changes': dict(Counter(r['stage'] for r in rows if r['stage'] != 'runner')),
         'stage_gain': {st: sum(ok(r, 'final_pred') - ok(r, 'runner_pred') for r in rows if r['stage'] == st) for st in {r['stage'] for r in rows if r['stage'] != 'runner'}}}
    if dataset == 'nhanes':
        s['food_correct'] = sum(ok(r, 'final_pred') for r in rows if r['gold'] != ABSTAIN)
        s['abstention_correct'] = sum(ok(r, 'final_pred') for r in rows if r['gold'] == ABSTAIN)
    summary[dataset] = s
(ROOT / f'experiments/paper1/results/final_gate_{arm}{os.environ.get("SWEEP_TAG", "")}/summary.json').write_text(json.dumps(summary, indent=1))
print(json.dumps(summary, indent=1))
