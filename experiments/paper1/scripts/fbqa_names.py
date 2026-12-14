"""Name and quantity checks for parser runs on the same recipes. The checklist (words a parsed name must keep) was
written on 3 December before the first gpt-oss-120b run. Usage: fbqa_names.py RUN.json [RUN.json ...]"""
import json, re, sys
from fractions import Fraction

MUST = [(r"milk, fluid, 1% fat", r"1 ?%|low.?fat|skim"), (r"milk, buttermilk", r"buttermilk"), (r"milk, canned, condensed", r"condensed"),
        (r"sauce, fish", r"fish"), (r"spices, thyme", r"thyme"), (r"cheese, parmesan", r"parmesan"), (r"cheese, cottage", r"cottage"),
        (r"nuts, almonds", r"almond"), (r"nuts, hazelnuts", r"hazelnut|filbert"), (r"nuts, cashew", r"cashew"), (r"nuts, walnuts", r"walnut"),
        (r"oil, olive", r"olive"), (r"cream, sour", r"sour"), (r"cream, fluid, heavy", r"heavy|whipping"),
        (r"butter, without salt", r"unsalted|without salt"), (r"spices, ginger", r"ginger"), (r"spices, garlic", r"garlic"),
        (r"spices, coriander", r"coriander"), (r"spices, curry", r"curry"), (r"spices, nutmeg", r"nutmeg"), (r"seeds, sesame", r"sesame"),
        (r"syrups, corn", r"corn"), (r"syrup, maple", r"maple"), (r"sugars, brown", r"brown"), (r"vinegar, cider", r"cider"),
        (r"leavening agents, baking powder", r"baking powder"), (r"leavening agents, yeast", r"yeast"),
        (r"salad dressing, caesar", r"caesar"), (r"bacon, meatless", r"meatless|vegetarian|vegan")]


def number(text):
    m = re.match(r"\s*(\d+(?:\.\d+)?(?:\s+\d+/\d+|/\d+)?)", text or "")
    if not m:
        return None
    return float(sum(Fraction(p) for p in m[1].split()))


runs = {p: json.load(open(p)) for p in sys.argv[1:]}
first = next(iter(runs.values()))
aligned = [i for i in range(len(first))
           if all("names" in R[i]["after"] and len(R[i]["after"]["names"]) == len(R[i]["lines"]) for R in runs.values())]
print("recipes with one row per line in every run:", len(aligned), "of", len(first))
for path, R in runs.items():
    kept = lost = qty_ok = qty_all = 0
    examples = []
    for i in aligned:
        a = R[i]["after"]
        for line, name, measure in zip(R[i]["lines"], a["names"], a["measurements"]):
            for source, need in MUST:
                if source in line:
                    ok = bool(re.search(need, name, re.I))
                    kept += ok
                    lost += not ok
                    if not ok:
                        examples.append(f"{source} -> {name}")
            want = number(line)
            if want is not None:
                qty_all += 1
                got = number(measure)
                qty_ok += got is not None and abs(got - want) <= 0.02 * want + 0.01
    print(f"{path.split('/')[-1]}: names kept {kept}/{kept + lost}, quantity number kept {qty_ok}/{qty_all}")
    print("   lost:", "; ".join(sorted(set(examples))))
