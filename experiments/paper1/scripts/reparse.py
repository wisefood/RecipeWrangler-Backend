"""Re-parse every cached benchmark input with the model served on :8008 and cache it under the given tag."""
import json, sys, os, time
sys.path.insert(0, 'experiments/paper1/matching/foodmapper')
import run_production_path as runner
tag, limit = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else None
keys = list(json.loads((runner.CACHE / 'llama8b.json').read_text()))
if len(sys.argv) > 2 and sys.argv[2].endswith('.csv'):  # optional: only the inputs of a CSV with an `input` column
    import csv
    wanted = {r['input'] for r in csv.DictReader(open(sys.argv[2]))}
    keys = [k for k in keys if k in wanted]
keys = keys[:limit]
t = time.time()
for i, k in enumerate(keys):
    s = time.time(); runner.parse_name(k, tag); time.sleep(float(os.environ.get('REPARSE_DUTY', 1.5)) * (time.time() - s))  # duty-cycle the GPU to stay near 40% compute
    if i % 50 == 0: print(i, len(keys), f'{time.time()-t:.0f}s', flush=True)
