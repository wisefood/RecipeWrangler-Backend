"""Per-ingredient causes of FoodBench-QA misses on TRAINING recipes, against the per-ingredient grams and nutrients in
the Recipe1M file. Grams and food values are swapped for the reference ones, one at a time. Reordered USDA labels,
saved parser answers, no model API call. Usage: fbqa_line_causes.py OUT.json"""
import collections, json, os, re, sys

os.environ["FBQA_FAKE"] = "1"
sys.path.insert(0, os.path.dirname(__file__))
import pandas  # noqa: E402,F401  (import before the matcher threads do)
import usda_table_run as u  # noqa: E402
import fbqa_miss_causes as mc  # noqa: E402
from fbqa_score import T1, within  # noqa: E402

R1M = "data/retired/recipe1m/processed/recipes_with_nutritional_info.json"
NUTR = {"protein_g": "pro", "sugars_g": "sug", "fat_g": "fat", "saturates_g": "sat"}
norm = lambda text: re.sub(r"[^a-z0-9]", "", text.casefold())


def main():
    os.environ["NUTRITION_MATCHING_RELEASE"] = u.RELEASE
    u.usda_engine(exact=False, order=True)
    raw = {r["case_id"]: r["raw"] for r in json.load(open(u.SAVED))}
    data = json.load(open(f"{u.OUT}/usda_order.json"))
    wanted = {norm(r["body"]) for r in data}
    reference = {}
    for x in json.load(open(R1M)):
        k = norm("".join(f"{q['text']}{n['text']}{i['text']}" for q, n, i in zip(x["quantity"], x["unit"], x["ingredients"])))
        if k in wanted:
            reference.setdefault(k, x)
    cover, causes, grams_off, values_off, recipes = collections.Counter(), {n: collections.Counter() for n in T1}, [], [], []
    for rec in data:
        cover["recipes"] += 1
        x = reference.get(norm(rec["body"]))
        rec["raw"] = raw[rec["case_id"]]
        try:
            mine, details = mc.our_run(rec)
        except Exception as e:  # one recipe must not stop the run
            cover["error"] += 1
            print(rec["case_id"], repr(e)[:120], flush=True)
            continue
        if x is None or len(x["weight_per_ingr"]) != len(details) or len(details) != len(rec["lines"]):
            cover["not aligned"] += 1
            continue
        cover["analysed"] += 1
        ref_g = x["weight_per_ingr"]
        ref_v = [{n: v[NUTR[n]] / g * 100 if g else 0.0 for n in T1} for v, g in zip(x["nutr_per_ingredient"], ref_g)]
        found = [d.get("matched_nutritional_ingredient") is not None for d in details]
        weights = mine["weights"]
        vals = [{n: float(d.get(mc.OURS[n]) or 0.0) if ok else 0.0 for n in T1} for d, ok in zip(details, found)]
        filled = [v if ok else r for v, ok, r in zip(vals, found, ref_v)]
        recipes.append({"gold": rec["gold"], "lines": rec["lines"], "g": weights, "rg": ref_g, "v": vals, "rv": ref_v, "found": found})
        missed = []
        for n in T1:
            gold = rec["gold"][n]
            ok = lambda g, v: (y := mc.per100(g, v, n)) is not None and within(n, gold, y)
            cover[f"checked {n}"] += 1
            if ok(weights, vals):
                cover[f"right {n}"] += 1
                continue
            missed.append(n)
            unmatched, grams, food = ok(weights, filled), ok(ref_g, vals), ok(weights, ref_v)
            causes[n]["unmatched ingredient" if not all(found) and unmatched else "grams" if grams and not food
                      else "food values" if food and not grams else "either grams or food values" if grams and food
                      else "unmatched and more" if not all(found) else "both grams and food values"] += 1
        if not missed:
            continue
        mass = sum(weights) or 1.0
        for line, name, d, g, rg, v, rv, ok_ in zip(rec["lines"], mine["names"], details, weights, ref_g, vals, ref_v, found):
            big = lambda delta, n: abs(delta) > 0.3 * max(0.8, 0.2 * rec["gold"][n])
            if abs(g - rg) > 0.25 * rg and abs(g - rg) > 5:
                grams_off.append([line, name, round(g, 1), round(rg, 1)])
            worst = [n for n in missed if ok_ and big((v[n] - rv[n]) * g / mass, n)]
            if worst:
                values_off.append([line, name, d.get("matched_nutritional_ingredient"), {n: [round(rv[n], 1), round(v[n], 1)] for n in worst}])
    json.dump({"coverage": cover, "causes": causes, "grams": grams_off, "values": values_off, "recipes": recipes}, open(sys.argv[1], "w"), indent=1)
    print(json.dumps(cover))
    for n in T1:
        print(n, dict(causes[n].most_common()))
    print("DONE")


if __name__ == "__main__":
    main()
