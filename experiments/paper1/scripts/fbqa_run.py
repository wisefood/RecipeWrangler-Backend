"""FoodBench-QA T1: ingredient lines -> production weight tool -> nutritional_tool_vector (new mode).
Condition A: quantities as written (the tool repairs "34 teaspoon" to 3/4). Condition B: literal ("34.0 teaspoon").
Name form: as written, or "_nc" with commas removed by this script (an input adapter, not part of the pipeline),
because the matcher reads each comma-separated part of a name as a separate food.
Usage: fbqa_run.py OUT.json N [SEED]"""
import json, os, random, re, sys, time

os.environ["NUTRITION_MATCHER_MODE"] = "new"
for flag in ("LIVE_WEIGHT_LLM_ENABLED", "RECIPE1M_LLM_FALLBACK_ENABLED", "CACHED_LLM_UNIT_GRAMS_ENABLED"):
    os.environ[flag] = "false"
_ALLOW = os.getenv("FBQA_ALLOW_OPENROUTER") == "1"  # only for the hosted line-parser run
for key in ("GROQ_API_KEY", "OPENAI_API_KEY") + (() if _ALLOW else ("OPENROUTER_API_KEY",)):
    os.environ[key] = ""  # .env loading does not override existing variables

from recipe_wrangler.tools.ingredient_weight_tool import ingredient_weight_tool_usda
from recipe_wrangler.tools.nutritional_calculator import nutritional_tool_vector

D = "experiments/paper1/foodbench_qa/data/raw"
QTY = r"\d+(?:\.\d+)?(?:-\d+(?:/\d+)?)?(?: \d+/\d+|/\d+)?"
UNIT = r"(?:cup|tablespoon|teaspoon|ounce|fl\. oz|g|ml|pound|pint|quart|gallon|liter|kg|mg|dash|pinch|glass|shot|drop|scoop|bushel)"
SPLIT = re.compile(rf", (?={QTY} {UNIT} )")
LINE = re.compile(rf"^({QTY}) ({UNIT}) (.+)$")
NUTRIENTS = {"energy_kcal": "energy_kcal", "fat_g": "fat_g", "protein_g": "protein_g",
             "sugars_g": "sugar_g", "saturates_g": "saturated_fat_g", "salt_g": "sodium_mg"}


def load():
    labels = {c["answer"].strip(): c for c in json.load(open(f"{D}/t1_ingredients_labels.json"))}
    for i, line in enumerate(l for l in open(f"{D}/t1_ingredients_prompts.txt") if l.startswith("[INST]")):
        prompt, answer = line.split("[/INST]")
        case = labels[answer.strip()]
        yield {"row": i, "case_id": case["case_id"], "gold": case["nutrients_per_100g"],
               "body": prompt.split("ingredients:", 1)[-1].strip()}


def literal(qty):
    """Same number, written so the slashless-fraction repair does not match it."""
    return qty + ".0" if qty.isdigit() else qty


def profile(case, parsed, literal_mode, no_commas):
    names = [m[3].replace(",", "") if no_commas else m[3] for m in parsed]
    measures = [f"{literal(m[1]) if literal_mode else m[1]} {m[2]}" for m in parsed]
    w = ingredient_weight_tool_usda.func(names, measures, return_details=True)
    weights = [float(x or 0.0) for x in w["weights"]]
    details = w["details"]
    unresolved = [names[i] for i, d in enumerate(details) if d.get("weight_grams") is None]
    out = {"weights": weights, "match_types": [d.get("match_type") for d in details], "unresolved_weight": unresolved}
    mass = sum(weights)
    if mass <= 0:
        return out
    r = nutritional_tool_vector.func(f"recipe {case['case_id']}", names, weights, measurements=measures, source="eu")
    totals = {k: r.get(f"total_{v}_eu") for k, v in NUTRIENTS.items()}
    out["release"] = r.get("catalogue_release")
    out["pred"] = {k: None if t is None else (t * 2.5 / 1000 if k == "salt_g" else t) * 100 / mass for k, t in totals.items()}
    out["matched"] = [d.get("matched_nutritional_ingredient") for d in r["details"]]
    out["kcal_per_100g"] = [d.get("energy_kcal_per_100g") for d in r["details"]]
    out["status"] = r.get("nutrition_status")
    out["why"] = [[x.get("match_confidence"), x.get("match_reason"), x.get("blockers")] for x in r["details"]]
    part = r.get("supported_partial_totals") or {}
    out["partial"] = {k: None if part.get(v) is None else (part[v] * 2.5 / 1000 if k == "salt_g" else part[v]) * 100 / mass
                      for k, v in NUTRIENTS.items()}
    return out


def main():
    out, n = sys.argv[1], int(sys.argv[2])
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261203
    cases = list(load())
    random.Random(seed).shuffle(cases)  # smoke test N is a prefix of the full sample
    profile({"case_id": "warm-up"}, [LINE.match("1 cup rice, white, raw")], False, False)
    results, start = [], time.time()
    for i, case in enumerate(cases[:n], 1):
        parts = SPLIT.split(case["body"])
        parsed = [m for m in map(LINE.match, parts) if m]
        rec = {**case, "lines": parts, "unparsed": [p for p in parts if not LINE.match(p)]}
        for cond, lit, no_commas in (("A", False, False), ("B", True, False), ("A_nc", False, True), ("B_nc", True, True)):
            try:
                rec[cond] = profile(case, parsed, lit, no_commas)
            except Exception as e:  # one recipe must not stop the run
                rec[cond] = {"error": repr(e)}
        results.append(rec)
        if i % 50 == 0 or i == n:
            json.dump(results, open(out, "w"))
            print(i, n, round(time.time() - start), flush=True)


if __name__ == "__main__":
    main()
