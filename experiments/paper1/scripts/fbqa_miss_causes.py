"""Why fbqa_fresh_run recipes miss. FoodBench lines are USDA SR Legacy descriptions, so each recipe's reference can be
rebuilt from SR (grams per household measure, nutrients per 100 g). Our grams and our food values are then swapped
for the SR ones, one at a time. No model call. Usage: fbqa_miss_causes.py RUN.json OUT.json"""
import collections, csv, json, os, sys
from fractions import Fraction

os.environ["FBQA_FAKE"] = "1"  # no model, API keys blanked
import fbqa_fresh_run as run  # noqa: E402
from fbqa_score import T1, within  # noqa: E402
from langchain_core.runnables import RunnableLambda  # noqa: E402

SR = "data/nutrition/composition_tables/usda/raw"
SR_NUTRIENT = {"203": "protein_g", "269": "sugars_g", "204": "fat_g", "606": "saturates_g"}
OURS = {"protein_g": "protein_per_100g", "sugars_g": "sugars_per_100g", "fat_g": "fat_per_100g",
        "saturates_g": "saturated_fat_per_100g"}
MASS = {"g": 1.0, "kg": 1000.0, "mg": 0.001, "ounce": 28.3495, "pound": 453.592}
ML = {"ml": 1.0, "liter": 1000.0, "teaspoon": 4.929, "tablespoon": 14.787, "cup": 236.588, "fl. oz": 29.574,
      "pint": 473.176, "quart": 946.353, "gallon": 3785.41}
SR_UNIT = {"tsp": "teaspoon", "tbsp": "tablespoon", "cup": "cup", "fl oz": "fl. oz", "pint": "pint",
           "quart": "quart", "gallon": "gallon", "dash": "dash", "pinch": "pinch", "drop": "drop"}


def rows(name):
    with open(f"{SR}/{name}", encoding="latin-1") as handle:
        yield from csv.reader(handle, delimiter="^", quotechar="~")


def key(text):
    return " ".join(text.casefold().split())


names = {key(r[2]): r[0] for r in rows("FOOD_DES.txt")}
values = collections.defaultdict(dict)
for r in rows("NUT_DATA.txt"):
    if r[1] in SR_NUTRIENT:
        values[r[0]][SR_NUTRIENT[r[1]]] = float(r[2])
portions = collections.defaultdict(list)
for r in rows("WEIGHT.txt"):
    portions[r[0]].append((float(r[2]), r[3].casefold(), float(r[4])))


def quantity(text):
    return float(sum(Fraction(part) for part in text.split("-")[0].split()))


def sr_grams(ndb, qty, unit):
    if unit in MASS:
        return qty * MASS[unit]
    found = {}
    for amount, description, grams in portions[ndb]:
        word = "fl oz" if description.startswith("fl oz") else description.split(",")[0].split(" ")[0]
        if word in SR_UNIT and amount:
            found.setdefault(SR_UNIT[word], grams / amount)
    if unit in found:
        return qty * found[unit]
    volume = next((u for u in found if u in ML), None)  # same food's density from another volume portion
    return qty * found[volume] * ML[unit] / ML[volume] if volume and unit in ML else None


def reference_line(line):
    m = run.LINE.match(line)
    if not m:
        return None
    ndb = names.get(key(m[3]))
    if ndb is None:
        return None
    grams = sr_grams(ndb, quantity(m[1]), m[2])
    if grams is None:
        return None
    return {"grams": grams, **{n: values[ndb].get(n, 0.0) for n in T1}}


def per100(grams, vals, nutrient):
    mass = sum(grams)
    return sum(g * v[nutrient] for g, v in zip(grams, vals)) / mass if mass else None


def our_run(rec):
    """Repeat the saved run for one recipe and keep the per-ingredient values."""
    answer = RunnableLambda(lambda _: run.p.ParsedIngredientLines(ingredients=rec["raw"]))
    fake = type("Saved", (), {"with_structured_output": lambda self, *a, **k: answer})()
    run.p._parser_llm = lambda *a, **k: (fake, "function_calling")
    entries = run.p.parse_ingredient_lines(rec["lines"], max_attempts=1)
    seen, tool = {}, run.nutritional_tool_vector

    def keep(*a, **k):
        seen["result"] = tool.func(*a, **k)
        return seen["result"]

    run.nutritional_tool_vector = type("Keep", (), {"func": staticmethod(keep)})
    try:
        out = run.after_parser(rec, entries, True)
    finally:
        run.nutritional_tool_vector = tool
    return out, seen["result"]["details"]


def main():
    data, out = json.load(open(sys.argv[1])), sys.argv[2]
    coverage, causes = collections.Counter(), collections.defaultdict(collections.Counter)
    foods, grams_off = collections.Counter(), collections.Counter()
    examples = {}
    for rec in data:
        coverage["recipes"] += 1
        ref = [reference_line(line) for line in rec["lines"]]
        coverage["lines"] += len(ref)
        coverage["lines_found_in_sr"] += sum(r is not None for r in ref)
        if any(r is None for r in ref):
            coverage["skipped_line_not_in_sr"] += 1
            continue
        ref_grams = [r["grams"] for r in ref]
        if not all(within(n, rec["gold"][n], per100(ref_grams, ref, n)) for n in T1):
            coverage["skipped_sr_does_not_rebuild_gold"] += 1
            continue
        mine, details = our_run(rec)
        if mine["names"] != rec["parser"]["names"] or len(details) != len(ref):
            coverage["skipped_rows_not_aligned"] += 1
            continue
        coverage["analysed"] += 1
        weights = mine["weights"]
        found = [d.get("matched_nutritional_ingredient") is not None for d in details]
        vals = [{n: float(d.get(OURS[n]) or 0.0) if ok else 0.0 for n in T1} for d, ok in zip(details, found)]
        filled = [v if ok else r for v, ok, r in zip(vals, found, ref)]
        for n in T1:
            gold = rec["gold"][n]
            coverage[f"checked_{n}"] += 1
            ok = lambda g, v: (x := per100(g, v, n)) is not None and within(n, gold, x)
            if ok(weights, vals):
                coverage[f"right_{n}"] += 1
                continue
            unmatched, grams, food = ok(weights, filled), ok(ref_grams, vals), ok(weights, ref)
            cause = ("unmatched ingredient" if not all(found) and unmatched else "grams" if grams and not food
                     else "food values" if food and not grams else "either grams or food values" if grams and food
                     else "unmatched and more" if not all(found) else "both grams and food values")
            causes[n][cause] += 1
            mass = sum(weights) or 1.0
            if cause in ("food values", "both grams and food values", "unmatched and more"):
                for line, name, d, g, v, r, matched in zip(rec["lines"], mine["names"], details, weights, vals, ref, found):
                    if matched and abs(v[n] - r[n]) * g / mass > 0.3 * max(0.8, 0.2 * gold):
                        pair = (run.LINE.match(line)[3], name, d["matched_nutritional_ingredient"])
                        foods[pair] += 1
                        examples[pair] = {n: [r[n], v[n]]}
            if cause in ("grams", "both grams and food values", "unmatched and more"):
                for line, g, rg in zip(rec["lines"], weights, ref_grams):
                    if abs(g - rg) > 0.25 * rg and abs(g - rg) > 5:
                        m = run.LINE.match(line)
                        grams_off[(m[3], m[2], round(rg / quantity(m[1]), 1), round(g / quantity(m[1]), 1))] += 1
    json.dump({"coverage": coverage, "causes": causes,
               "foods": [[*k, c, examples[k]] for k, c in foods.most_common()],
               "grams": [[*k, c] for k, c in grams_off.most_common()]}, open(out, "w"), indent=1)
    print(json.dumps(coverage, indent=1))
    for n in T1:
        print(n, dict(causes[n].most_common()))


if __name__ == "__main__":
    main()
