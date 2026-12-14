"""FoodSEM per-concept test rows (5-fold, FoodOn) -> unique (concept, gold set) pairs for cafeteria_run.py.
Usage: foodsem_pairs.py DS(fcd|sa) CSV_DIR OUT_PAIRS.csv ; FoodSEM files from github.com/matejMartinc/FoodSEM/results/FoodSEM/."""
import csv, glob, sys, collections
csv.field_size_limit(10**8)
ds, d, out = sys.argv[1:4]
ids = lambda t: sorted(x.rsplit("/", 1)[1] for x in t.split() if x.strip())
pairs = collections.Counter()
for f in sorted(glob.glob(f"{d}/{ds}_*.csv")):
    for r in csv.DictReader(open(f, newline="")):
        if r["concept"].strip():
            pairs[(r["concept"].strip().lower(), tuple(ids(r["true_entities"])))] += 1
with open(out, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["mention", "foodon_ids", "other_ids", "n_occurrences"])
    for (m, g), n in sorted(pairs.items()):
        w.writerow([m, ";".join(i for i in g if i.startswith("FOODON_")), ";".join(i for i in g if not i.startswith("FOODON_")), n])
print(ds, len(pairs), "pairs,", sum(pairs.values()), "rows")
