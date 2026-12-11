"""Score fbqa_run.py output: T1 with the task's EU 1169/2011 tolerance rule, T2 traffic lights from the same values.
Usage: fbqa_score.py RUN.json"""
import json, re, sys

D = "experiments/paper1/foodbench_qa/data/raw"
CONDS = ("A", "B", "A_nc", "B_nc")
T1 = ("protein_g", "sugars_g", "fat_g", "saturates_g")
FSA = {"fat_g": ("fat", 3.0, 17.5), "saturates_g": ("saturates", 1.5, 5.0),
       "sugars_g": ("sugars", 5.0, 22.5), "salt_g": ("salt", 0.3, 1.5)}  # per 100 g: green <= low, red > high


def within(nutrient, true, pred):  # copy of the official nutrient_accuracy_parser.py rules
    d = abs(true - pred)
    if nutrient == "saturates_g":
        return d <= (0.8 if true < 4 else 0.2 * true)
    if true <= 10:
        return d <= (1.5 if nutrient == "fat_g" else 2)
    return d <= (0.2 * true if true <= 40 else 8)


def light(value, low, high):
    return "green" if value <= low else "red" if value > high else "orange"


def is_complete(rec, cond):
    x = rec[cond]
    return not rec["unparsed"] and not x.get("unresolved_weight") and "pred" in x and all(x["pred"][k] is not None for k in T1)


def value(rec, cond, nutrient, mode):
    """strict: complete recipes only, else a miss. partial: the pipeline's supported partial totals."""
    x = rec[cond]
    if mode == "strict":
        return x["pred"][nutrient] if is_complete(rec, cond) else None
    return x.get("partial", {}).get(nutrient)


def t1(rows, cond):
    done = [r for r in rows if is_complete(r, cond)]
    print(f"  {cond:5s} complete {len(done)}/{len(rows)}")
    for label, subset, mode in (("strict, incomplete = miss", rows, "strict"), ("complete recipes only", done, "strict"),
                                ("partial totals", rows, "partial")):
        cells = []
        for n in T1:
            hit = sum(1 for r in subset if (v := value(r, cond, n, mode)) is not None and within(n, r["gold"][n], v))
            cells.append(f"{n[:-2]} {100 * hit / len(subset):5.1f}%" if subset else f"{n[:-2]}   n/a")
        print(f"      {label:27s}", "  ".join(cells))


def body(prompt):
    return prompt.split("ingredients:", 1)[-1].strip()


def main():
    rows = json.load(open(sys.argv[1]))
    errors = {c: sum("error" in r[c] for r in rows) for c in CONDS}
    # A recipe is affected when reading its quantities literally changes the computed grams.
    affected = [r for r in rows if r["A"].get("weights") != r["B"].get("weights")]
    clean = [r for r in rows if r["A"].get("weights") == r["B"].get("weights")]
    print(f"recipes {len(rows)}, errors {errors}, releases {sorted({r['A'].get('release') for r in rows} - {None})}")
    print("recipes with unparsed lines:", sum(bool(r["unparsed"]) for r in rows))
    for name, subset in (("ALL", rows), ("slashless-fraction recipes", affected), ("clean recipes", clean)):
        print(f"\n=== T1 {name}: {len(subset)}")
        for c in CONDS:
            t1(subset, c)

    lights = {}
    for line in open(f"{D}/t2_ingredients_prompts.txt"):
        if line.startswith("[INST]"):
            prompt, answer = line.split("[/INST]")
            lights[body(prompt)] = dict(re.findall(r"(fat|salt|saturates|sugars) - (\w+)", answer))
    joined = [(r, lights[r["body"]]) for r in rows if r["body"] in lights and len(lights[r["body"]]) == 4]
    same = [light(r["gold"][n], lo, hi) == g[k] for r, g in joined for n, (k, lo, hi) in FSA.items()]
    print(f"\n=== T2 joined {len(joined)}/{len(rows)}; thresholds applied to gold values reproduce gold lights: "
          f"{sum(same)}/{len(same)}; labels {sorted({v for _, g in joined for v in g.values()})}")
    for c in CONDS:
        for mode in ("strict", "partial"):
            cells, f1s = [], []
            for n, (k, lo, hi) in FSA.items():
                pairs = [(g[k], None if (v := value(r, c, n, mode)) is None else light(v, lo, hi)) for r, g in joined]
                per = []
                for colour in ("green", "orange", "red"):
                    tp = sum(g == p == colour for g, p in pairs)
                    total = sum(g == colour for g, _ in pairs) + sum(p == colour for _, p in pairs)
                    per.append(2 * tp / total if total else 0.0)
                f1s += per
                cells.append(f"{k} " + "/".join(f"{x:.2f}" for x in per))
            print(f"  {c:5s} {mode:7s} macro F1 {sum(f1s) / 12:.2f} | green/orange/red:", "  ".join(cells))


if __name__ == "__main__":
    main()
