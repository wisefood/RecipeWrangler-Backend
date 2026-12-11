"""Judge run, same prompt and settings as 2026-12-04. Ladder: top suggestion of A and C (PROTOCOL.md).
Pairs answered on 4 and 7 December are reused. Usage: python judge.py dry|main <model id> <cap USD> (main makes paid calls)."""
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from dotenv import load_dotenv

JOUT = Path(__file__).resolve().parent
HERE_J = JOUT.parent / 'paper2-judge-run-2026-12-04'
ROOT = JOUT.parents[2]
GATES = HERE_J.parent / 'paper2-hummus-fixed-2026-12-04' / 'gates.py'
mode, MODEL, CAP = sys.argv[1], sys.argv[2], float(sys.argv[3])
load_dotenv(ROOT / '.env')
PROMPT = (ROOT / 'docs/paper-2-results.md').read_text().split('```text\n')[1].split('```')[0]

__file__ = str(GATES)
exec(GATES.read_text().split('\nrows = []\n')[0])
directions = df.directions.fillna('').astype(str).tolist()


def recipe(i):
    return f"Title: {df.title[i]}\nIngredients: {', '.join(sorted(foods[i]))}\nInstructions: {directions[i]}"



res = pd.read_csv(JOUT / 'results_titlefirst.csv')
res = res[res.answered == 1]
links, pairs = [], {}
for x in res.itertuples():
    query, suggestion = int(x.recipe_id), int(x.suggestion)
    links.append(dict(query=query, system='C titlefirst', suggestion=suggestion))
    pairs[(query, suggestion)] = (pos[query], pos[suggestion])
done_before = {(r['query'], r['suggestion']) for f in ('paper2-judge-run-2026-12-04/main_raw.jsonl', 'paper2-hease-coursetags-2026-12-07/judge_raw.jsonl', 'paper2-hease-ladder-2026-12-07/judge_raw.jsonl')
               for r in map(json.loads, (JOUT.parent / f).read_text().splitlines()) if r['answer']}
todo = [p for p in pairs if p not in done_before]
rng = np.random.default_rng(20261207)
jobs = [(p, 1) for p in todo] + [(todo[i], 2) for i in rng.choice(len(todo), round(0.1 * len(todo)), replace=False)]
jobs = [jobs[i] for i in rng.permutation(len(jobs))]
print(f'{mode}: {len(links)} links, {len(pairs)} pairs, {len(pairs) - len(todo)} reused, {len(todo)} new, {len(jobs)} calls, cap USD {CAP}', flush=True)
if mode == 'dry':
    q, i = pairs[todo[0]]
    print(PROMPT[:300], '\n---\n', recipe(q)[:500], '\n---\n', recipe(i)[:500])
    sys.exit()
assert mode == 'main'
(JOUT / 'judge_titlefirst_links.json').write_text(json.dumps(links))
out = JOUT / 'judge_titlefirst_raw.jsonl'
assert not out.exists(), f'{out.name} exists: this set was already run'
lock, spent = threading.Lock(), [0.0]


def call(job):
    (query, suggestion), repeat = job
    q, i = pairs[(query, suggestion)]
    user = f'ORIGINAL\n{recipe(q)}\n\nRECOMMENDATION\n{recipe(i)}\n\nDietary restrictions: none'
    payload = {'model': MODEL, 'temperature': 0, 'seed': 0, 'max_tokens': 3000, 'reasoning': {'enabled': True}, 'usage': {'include': True},
               'provider': {'order': ['wafer/fp8'], 'allow_fallbacks': False}, 'messages': [{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': user}]}
    row = dict(query=query, suggestion=suggestion, repeat=repeat, answer=None, cost=0, tokens_in=0, tokens_out=0, tries=0)
    while row['answer'] is None and row['tries'] < 4 and spent[0] < CAP:
        row['tries'] += 1
        try:
            body = requests.post('https://openrouter.ai/api/v1/chat/completions', timeout=120, headers={'Authorization': f"Bearer {os.environ['OPENROUTER_API_KEY']}"}, json=payload).json()
            u = body.get('usage') or {}
            with lock:
                spent[0] += u.get('cost') or 0
            row['cost'] += u.get('cost') or 0
            row['tokens_in'] += u.get('prompt_tokens', 0)
            row['tokens_out'] += u.get('completion_tokens', 0)
            row['provider'] = body.get('provider')
            row['text'] = body['choices'][0]['message']['content'] or ''
            row['answer'] = json.loads(re.search(r'\{.*\}', row['text'], re.S).group())
        except Exception as e:  # one failed call must not stop the run
            row['error'] = type(e).__name__
    with lock, out.open('a') as f:
        f.write(json.dumps(row) + '\n')
    return row


with ThreadPoolExecutor(3) as pool:
    done = list(pool.map(call, jobs))
answered = sum(r['answer'] is not None for r in done)
print(f"answered {answered}/{len(done)}; cost USD {sum(r['cost'] for r in done):.4f}; tokens in {sum(r['tokens_in'] for r in done)} out {sum(r['tokens_out'] for r in done)}")
