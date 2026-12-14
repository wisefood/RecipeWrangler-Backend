"""Categorise the CafeteriaFCD misses of one run. Usage: cafeteria_misses.py RUN.csv OUT.csv [ontology_dump.json]
Ontology labels/ancestors come from the FoodOntoRAG Zenodo dump (CC BY 4.0), used only for analysis, not for matching."""
import csv, json, re, sys, collections as C

run, out = sys.argv[1], sys.argv[2]
dump = json.load(open(sys.argv[3] if len(sys.argv) > 3 else "analysis/foodontorag/ontology_dump.json"))
cur = lambda i: i.replace("_", ":", 1)
lab = lambda i: (dump.get(cur(i)) or {}).get("label", "?")
anc = lambda i: {a.replace(":", "_", 1) for a in (dump.get(cur(i)) or {}).get("ancestors", [])}
stem = lambda w: re.sub(r"(es|s)$", "", w.lower())
toks = lambda t: {stem(w) for w in re.findall(r"[a-z]+", t.lower()) if w not in {"food", "product", "or", "and", "raw", "whole"}}

def cat(r):
    gold = [g for g in r["gold_foodon"].split(";") if g]
    if not gold: return "no FoodOn gold (not scorable)"
    mt = toks(r["mention"]); overlap = any(mt & toks(lab(g)) for g in gold)
    p = r["pred"]
    if not p:
        return "abstained, gold label shares words with mention" if overlap else "abstained, gold label unrelated to mention"
    if any(p in anc(g) for g in gold): return "predicted a broader class than gold"
    if any(g in anc(p) for g in gold): return "predicted a narrower class than gold"
    if not overlap: return "predicted a class, gold unrelated to mention"
    if any(anc(p) & anc(g) - {"BFO_0000040"} for g in gold): return "sibling/other branch, gold shares words"
    return "different class, gold shares words"

rows = [r for r in csv.DictReader(open(run)) if r["correct"] == "0"]
with open(out, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["category", "mention", "pred", "pred_label", "gold_labels", "n_occ"])
    cats = C.Counter()
    for r in rows:
        c = cat(r); cats[c] += 1
        w.writerow([c, r["mention"], r["pred"], lab(r["pred"]) if r["pred"] else "", " | ".join(lab(g) for g in r["gold_foodon"].split(";") if g)[:200], ""])
print(len(rows), "misses")
for c, n in cats.most_common(): print(f"{n:4d}  {c}")
