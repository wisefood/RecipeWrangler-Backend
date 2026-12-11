"""Open Food Facts: FoodOntoRAG's selections (Zenodo 17347785) -> pairs file for cafeteria_run.py. No expert verdicts exist, so 'gold' = their selection (agreement analysis, not accuracy)."""
import csv, json, collections
d = json.load(open("analysis/foodontorag/mapped_ingredients_ontorag.json"))
rows = [(m["original_ingredient"].strip().lower(), (m["mapping_result"].get("id") if isinstance(m["mapping_result"], dict) else "") or "")  # 4 rows are the string "No mapping found"
        for p in d.values() for m in p["mapped_ingredients"]]
c = collections.Counter(rows)
with open("experiments/paper1/scripts/data/off_ontorag_pairs.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["mention", "foodon_ids", "other_ids", "n_occurrences"])
    for (m, i), n in sorted(c.items()):
        i = i.replace(":", "_", 1)
        w.writerow([m, i if i.startswith("FOODON_") else "", "" if i.startswith("FOODON_") else i, n])
print(len(rows), "ingredient rows,", len(c), "unique pairs;", sum(1 for _, i in rows if not i), "without a selected id")
