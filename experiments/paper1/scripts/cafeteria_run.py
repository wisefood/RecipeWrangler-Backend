"""Run the production FoodOn linker on the CafeteriaFCD pairs. Usage: cafeteria_run.py OUT.csv [N] [SYN]
SYN = prod (production) | none (default, labels only) | exact | all | pool | pool_specific (pool + deepest class of an ancestor chain sharing the same label/synonym string)
(pool: (index built only from FoodOntoRAG's ontology_dump.json, all namespaces, labels + all synonyms): eval-only arm that adds FoodOn synonyms from the owl snapshot to the exact-label index."""
import csv, re, sys, time
import torch
from recipe_wrangler.utils import foodon_matching as fm
from recipe_wrangler.utils.get_embeddings import get_embeddings
from recipe_wrangler.utils.neo4j_utils import driver

torch.set_num_threads(4)
import os
SRC = os.environ.get("PAIRS", "experiments/paper1/scripts/data/cafeteria_foodon_pairs.csv")
out, n = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] != "0" else None
SYN = sys.argv[3] if len(sys.argv) > 3 else "none"

rows = list(csv.DictReader(open(SRC)))  # all 948; score the 878 with a FoodOn gold ID as primary
if n:
    rows = rows[:: max(1, len(rows) // n)][:n]  # even spread over the sorted list

get_embeddings("warm-up")  # cold-start cost paid before timing
if SYN == "owl":  # our owl snapshot: labels + EVERY synonym property, all namespaces
    from foodon_synonyms import load_all
    allc = load_all()
    class _Rows:
        def run(self, _q):
            return [{"id": k, "label": v[0]} for k, v in allc.items() if v[0]]
    index = fm.fetch_label_index(_Rows())
    from collections import defaultdict
    cand = defaultdict(set)
    for k, v in allc.items():
        for syn in v[1]:
            cand[fm.normalize_foodon_label(syn)].add(k)
    for key, ids in cand.items():
        if len(ids) == 1 and key not in index:
            index[key] = next(iter(ids))
elif SYN in ("pool", "pool_specific", "pool_literal"):  # same candidate universe as FoodOntoRAG; production normalisation and identity filter reused
    import json
    d = json.load(open("analysis/foodontorag/ontology_dump.json"))
    class _Rows:
        def run(self, _q):
            return [{"id": k.replace(":", "_", 1), "label": v["label"]} for k, v in d.items() if v.get("label")]
    extra = {"synonyms": {k.replace(":", "_", 1): v.get("synonyms", []) for k, v in d.items()},
             "obsolete": [k.replace(":", "_", 1) for k, v in d.items() if (v.get("label") or "").startswith("obsolete")]}
    index = fm.fetch_label_index(_Rows(), extra)  # production index rules over their pool
    from collections import defaultdict
    cand = defaultdict(set)
    for k, v in d.items():
        for syn in v.get("synonyms", []):
            cand[fm.normalize_foodon_label(syn)].add(k.replace(":", "_", 1))
    if SYN == "pool_literal":  # a literal synonym beats a label that only matches after dropping " food product"
        lit = {fm.normalize_foodon_label(v["label"]) for v in d.values() if v.get("label")}
        over = 0
        for key, ids in cand.items():
            if len(ids) == 1 and key not in lit and key in index and index[key] != next(iter(ids)):
                index[key] = next(iter(ids)); over += 1
        print("literal-synonym overrides", over, flush=True)
    if SYN == "pool_specific":
        keys = defaultdict(set)
        for k, v in d.items():
            if k.startswith("FOODON:") and v.get("label"):
                keys[fm.normalize_foodon_label(re.sub(r"\s+food product$", "", v["label"].strip(), flags=re.I))].add(k)
                for syn in v.get("synonyms", []):
                    keys[fm.normalize_foodon_label(syn)].add(k)
        over = 0
        for key, ids in keys.items():
            if len(ids) > 1:
                deepest = max(ids, key=lambda i: len(d[i]["ancestors"]))
                if all(o in d[deepest]["ancestors"] for o in ids - {deepest}):
                    if index.get(key) != deepest.replace(":", "_", 1): over += 1
                    index[key] = deepest.replace(":", "_", 1)
        print("specificity overrides", over, flush=True)
elif SYN == "prod":  # the production path, synonyms included
    from recipe_wrangler.repositories.neo4j_recipes import _get_foodon_label_index
    with driver.session() as s:
        index = _get_foodon_label_index(s)
else:
    with driver.session() as s:
        index = fm.fetch_label_index(s)
if SYN in ("exact", "all"):
    from collections import defaultdict
    from foodon_synonyms import load, TYPES
    types = TYPES[:1] if SYN == "exact" else TYPES
    with driver.session() as s:
        label_keys = {fm.normalize_foodon_label(re.sub(r"\s+food product$", "", x["label"].strip(), flags=re.I)) for x in s.run("MATCH (f:FoodOnClass) WHERE f.label IS NOT NULL RETURN f.label AS label")}
    cand = defaultdict(set)
    for cid, by in load().items():
        for t in types:
            for syn in by[t]:
                cand[fm.normalize_foodon_label(syn)].add(cid)
    added = 0
    for key, ids in cand.items():  # a real label always wins; ambiguous synonyms are dropped
        if len(ids) == 1 and key not in label_keys and key not in index:
            index[key] = next(iter(ids)); added += 1
    print("synonym keys added", added, flush=True)
print("label index", len(index), "rows", len(rows), flush=True)

with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["mention", "gold_foodon", "gold_other", "pred", "method", "confidence", "approximate", "correct", "correct_any", "ms"])
    ok = 0
    for r in rows:
        t = time.perf_counter()
        try:
            hit = fm.match_ingredient_to_foodon(r["mention"], index)
        except Exception as e:  # one failure must not stop the run
            hit = None; print("ERR", r["mention"], e, flush=True)
        ms = round((time.perf_counter() - t) * 1000)
        pred, method, conf, approx = hit if hit else ("", "none", "", "")
        c = bool(pred) and pred in r["foodon_ids"].split(";")
        ca = bool(pred) and pred in (r["foodon_ids"] + ";" + r["other_ids"]).split(";")
        ok += c
        w.writerow([r["mention"], r["foodon_ids"], r["other_ids"], pred, method, conf, approx, int(c), int(ca), ms])
print(f"correct {ok}/{len(rows)}")
