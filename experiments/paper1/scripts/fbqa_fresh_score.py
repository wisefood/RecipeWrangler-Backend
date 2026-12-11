"""Score fbqa_fresh_run.py output with the task's tolerance rule and FSA thresholds.
Usage: fbqa_fresh_score.py RUN.json"""
import json, re, sys

from fbqa_score import D, FSA, body, light, t1, value

CONDS = ("no_parser", "parser_nofix", "parser")
rows = json.load(open(sys.argv[1]))
print(f"recipes {len(rows)}, errors", {c: sum("error" in r[c] for r in rows) for c in CONDS},
      "releases", sorted({r[c].get("release") for r in rows for c in CONDS} - {None}))
print("\n=== T1 nutrients within EU tolerances")
for c in CONDS:
    t1(rows, c)
lights = {}
for line in open(f"{D}/t2_ingredients_prompts.txt"):
    if line.startswith("[INST]"):
        prompt, answer = line.split("[/INST]")
        lights[body(prompt)] = dict(re.findall(r"(fat|salt|saturates|sugars) - (\w+)", answer))
joined = [(r, lights[r["body"]]) for r in rows if r["body"] in lights and len(lights[r["body"]]) == 4]
print(f"\n=== T2 traffic lights, {len(joined)} recipes joined: macro F1 over 12 nutrient and colour classes")
for c in CONDS:
    for mode in ("strict", "partial"):
        f1s = []
        for n, (k, lo, hi) in FSA.items():
            pairs = [(g[k], None if (v := value(r, c, n, mode)) is None else light(v, lo, hi)) for r, g in joined]
            for colour in ("green", "orange", "red"):
                tp = sum(g == q == colour for g, q in pairs)
                total = sum(g == colour for g, _ in pairs) + sum(q == colour for _, q in pairs)
                f1s.append(2 * tp / total if total else 0.0)
        print(f"  {c:13s} {mode:7s} {sum(f1s) / 12:.2f}")
print("\n=== ingredient lines")
for c in CONDS:
    matched = [m for r in rows for m in r[c].get("matched", [])]
    print(f"  {c:13s} unmatched {sum(m is None for m in matched)}/{len(matched)}")
