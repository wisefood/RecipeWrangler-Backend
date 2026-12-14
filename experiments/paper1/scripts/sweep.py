"""Frozen Paper 1 step-1 pipeline: both datasets, both halves, one gate arm. usage: sweep.py on|off
Offline, CPU only, cached line parses (analysis/foodmapper-parse-cache/llama8b.json). Nothing written to production stores."""
import functools
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'experiments/paper1/matching/foodmapper'))
import run_production_path as runner

arm = sys.argv[1]
runner.parse_name = functools.cache(runner.parse_name)
catalogue, catalogues = runner.OfflineCatalogue, {}
for half in (0, 1):
    for dataset in ('asa24', 'nhanes'):
        print(f'{dataset} half={half} gate={arm}', flush=True)
        if dataset not in catalogues:
            labels, _ = runner.load_asa() if dataset == 'asa24' else runner.nh.load_benchmark()
            catalogues[dataset] = catalogue(labels)
        runner.OfflineCatalogue = lambda targets, d=dataset: catalogues[d]
        sys.argv = ['run_production_path.py', dataset, '--half', str(half),
                    '--output-dir', str(ROOT / f'experiments/paper1/results/frozen_gate_{arm}{os.environ.get("SWEEP_TAG", "")}/{dataset}'),
                    '--parse', 'llama8b', '--trial', 'precut', '--reordered-fields', '--label-evidence',
                    '--tiered', '--specific-identity', '--source-evidence', '--label-variants',
                    '--typed-beverage', '--veto-abstain', '--nutrition-gate', arm, '--shortlist', '25']
        runner.main()
