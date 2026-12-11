"""Dijon school-meal check of the sustainability factors (Dahmani et al. 2022, Front. Nutr. 9:997144; data https://osf.io/fk7cq/).

Reference: AGRIBALYSE 3.0 climate_change per sub-recipe (one record each) x central-kitchen portion, summed to dishes and meals.
Ours: `factor_for` on an English name per sub-recipe (dijon_english_names.txt, translated by hand from the French names without
looking at the reference mapping; the 12 'saute' names were retranslated 'diced X' after the first run). No parser, no LLM.
Not committed: the OSF files carry no licence, and dijon_english_names.txt sits in the gitignored data/ folder (local only). Download them first:
  for p in ewnpr:recipe wc45z:dish jxbrq:meal; do curl -sL -o DIR/${p#*:}.xlsx https://osf.io/download/${p%:*}/; done
Usage: uv run python evaluation/sustainability/scripts/dijon_eval.py DIR
"""
import collections, json, re, statistics as st, sys
from pathlib import Path

import openpyxl

from recipe_wrangler.tools.sustainability_factors import factor_for

DIR = Path(sys.argv[1])
NAMES = Path(__file__).resolve().parents[1] / "data/dijon_english_names.txt"
COOKED = re.compile(r"cuit|braisé|grillé|poêlé|rôti|bouilli|vapeur|appertis")


def sheet(name, tab):
    rows = list(openpyxl.load_workbook(DIR / name, read_only=True, data_only=True)[tab].iter_rows(values_only=True))
    return rows[0], rows[1:]


def spearman(a, b):
    rank = lambda x: [sorted(x).index(v) for v in x]
    ra, rb, n = rank(a), rank(b), len(a)
    return 1 - 6 * sum((i - j) ** 2 for i, j in zip(ra, rb)) / (n * (n * n - 1))


def line(label, pairs):
    ratios = [o / t for t, o in pairs if t > 0 and o > 0]
    q = st.quantiles(ratios, n=4)
    return (f"| {label} | {len(pairs)} | {spearman([p[0] for p in pairs], [p[1] for p in pairs]):.2f} | {st.median(ratios):.2f} "
            f"| {q[0]:.2f}-{q[2]:.2f} | {sum(.5 <= r <= 1.5 for r in ratios) / len(ratios):.0%} |")


en = dict(l.rstrip("\n").split("|", 1) for l in NAMES.open())
h, rows = sheet("recipe.xlsx", "recipe_data")
ix = {c: i for i, c in enumerate(h)}
subs = {}
for r in rows:
    if not r[0]:
        continue
    try:
        cf = float(r[ix["climate_change"]])
    except (TypeError, ValueError):
        cf = None
    portion = float(r[2] or 0)
    ours = factor_for(en[r[0]], portion)
    subs[r[0]] = dict(name=r[1], portion=portion, cf=cf, ours=ours[0], src=ours[1], agb=r[ix["agb_name"]] or "",
                      deg=r[ix["agb_matchdegree"]], cq=r[ix["ciqual_matchdegree"]])
out = ["# Dijon school meals vs our factors", "", "| Level | n | Spearman | median ours/theirs | quartiles | within ±50% |", "|---|---|---|---|---|---|"]
both = [s for s in subs.values() if s["cf"] and s["ours"]]
out.append(line("sub-recipe per-kg factor", [(s["cf"], s["ours"]) for s in both]))
for label, grp in (("  raw-state reference records", [s for s in both if not COOKED.search(s["agb"])]),
                   ("  cooked/canned reference records", [s for s in both if COOKED.search(s["agb"])])):
    out.append(line(label, [(s["cf"], s["ours"]) for s in grp]))


def total(codes, which):
    t, full = 0.0, True
    for c in codes:
        s = subs.get(c)
        v = s and s[which]
        if not v:
            full = False
            continue
        t += s["portion"] * v / 1000
    return t, full


dh, dr = sheet("dish.xlsx", "dish_data")
dishes = {r[0]: [c for c in r[2:5] if c and c != "NA"] for r in dr if r[0]}
dp = [(a, b) for c in dishes for (a, fa), (b, fb) in [(total(dishes[c], "cf"), total(dishes[c], "ours"))] if fa and fb and a > 0 and b > 0]
out.append(line("dish per portion, fully matched dishes", dp))
mh, mr = sheet("meal.xlsx", "meal_data")
mi = {c: i for i, c in enumerate(mh)}
allm, full = [], []
for r in mr:
    if not r[0]:
        continue
    codes = [c for k in ("starter_code", "dish_code1", "dish_code2", "dairyproduct_code", "dessert_code", "bread_code") if (c := r[mi[k]]) and c != "NA"]
    parts = [c for d in codes for c in dishes.get(d, [d])]
    (a, fa), (b, fb) = total(parts, "cf"), total(parts, "ours")
    allm.append((a, b))
    if fa and fb and a > 0:
        full.append((a, b))
out.append(line("meal, all (unmatched items = 0)", allm))
out.append(line("meal, only meals fully matched", full))
ref = [a for a, _ in allm]
tot = sum(s["portion"] * s["cf"] / 1000 for s in subs.values() if s["cf"])
miss = sum(s["portion"] * s["cf"] / 1000 for s in subs.values() if s["cf"] and not s["ours"])
out += ["", f"- Reference meal total reproduces the paper: mean {st.mean(ref):.2f} kg, SD {st.pstdev(ref):.2f} (paper 1.8 / 1.0)",
        f"- Sub-recipes {len(subs)}; we return a factor for {sum(bool(s['ours']) for s in subs.values())}; sources {dict(collections.Counter(s['src'] for s in subs.values()))}",
        f"- Summed meal totals: reference {sum(ref):.0f} kg CO2e, ours {sum(b for _, b in allm):.0f} kg; {miss / tot:.0%} of reference CO2e sits on sub-recipes we cannot match",
        f"- Their mapping: AGRIBALYSE link degree {dict(collections.Counter(s['deg'] for s in subs.values()))}; CIQUAL degree {dict(collections.Counter(s['cq'] for s in subs.values()))}"]
print("\n".join(out))
