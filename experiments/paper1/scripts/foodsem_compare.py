"""Paired comparison on FoodSEM's own held-out test rows. Usage: foodsem_compare.py DS CSV_DIR  (needs results/cafeteria/fs_<DS>_{none,pool}.csv)
FoodSEM 'hit' = its predicted set shares an ID with the gold set (it may output several IDs); 'exact' = identical set. Ours returns one ID."""
import csv, glob, sys, collections
csv.field_size_limit(10**8)
ds, d = sys.argv[1:3]
ids = lambda t: sorted(x.rsplit("/", 1)[1] for x in t.split() if x.strip())
ours = {}
for arm in ("none", "pool"):
    for r in csv.DictReader(open(f"experiments/paper1/results/cafeteria/fs_{ds}_{arm}.csv")):
        ours[arm, r["mention"], tuple(sorted((r["gold_foodon"] + ";" + r["gold_other"]).strip(";").split(";")))] = r
R = collections.defaultdict(int)
for f in sorted(glob.glob(f"{d}/{ds}_*.csv")):
    for r in csv.DictReader(open(f, newline="")):
        if not r["concept"].strip(): continue
        tl = ids(r["true_entities"])  # list, duplicates kept: same key as foodsem_pairs.py
        t, p = set(tl), set(ids(r["predicted_entities"]))
        k = (r["concept"].strip().lower(), tuple(tl))
        R["rows"] += 1
        R["fs_hit"] += bool(t & p); R["fs_exact"] += (t == p and bool(p)); R["fs_empty"] += not p
        tf = {i for i in t if i.startswith("FOODON_")}; pf = {i for i in p if i.startswith("FOODON_")}
        R["fs_hit_foodon_gold"] += bool(tf & pf); R["rows_with_foodon_gold"] += bool(tf)
        for arm in ("none", "pool"):
            o = ours[arm, *k]
            R[f"ours_{arm}_foodon"] += o["correct"] == "1"
            R[f"ours_{arm}_any"] += o["correct_any"] == "1"
n = R["rows"]; nf = R["rows_with_foodon_gold"]
print(f"{ds}: {n} held-out concept rows ({nf} with a FoodOn gold ID)")
print(f"FoodSEM  empty prediction {R['fs_empty']} ({100*R['fs_empty']/n:.1f}%) | hit any gold {R['fs_hit']} ({100*R['fs_hit']/n:.1f}%) | exact set {R['fs_exact']} ({100*R['fs_exact']/n:.1f}%) | hit FoodOn gold only {R['fs_hit_foodon_gold']} ({100*R['fs_hit_foodon_gold']/n:.1f}% of all rows)")
for arm, name in (("none", "ours production"), ("pool", "ours their-pool")):
    print(f"{name:16s} FoodOn-gold hit {R[f'ours_{arm}_foodon']} ({100*R[f'ours_{arm}_foodon']/n:.1f}%) | any-gold hit {R[f'ours_{arm}_any']} ({100*R[f'ours_{arm}_any']/n:.1f}%)")
