"""Score the production allergen detector against HelloFresh UK allergen declarations.

Input: results/hellofresh_allergens/sample.json (from hellofresh_scrape.py).
Output: summary.json, per_allergen.csv, misses.csv in the same folder, and prints the section for docs/paper-1-results.md.
Our side sees ingredient names only (no HelloFresh allergen annotations). Cross-contact ("traces of") labels are not scored.
Run: uv run --offline --no-sync python experiments/paper1/scripts/hellofresh_allergens.py
"""
import collections, csv, json, math, re
from pathlib import Path
from recipe_wrangler.repositories.neo4j_recipes import detect_allergen_evidence_from_names as detect

R = Path(__file__).resolve().parents[1] / 'results'
D = R / 'hellofresh_allergens'
data = json.load(open(D / 'sample.json'))

BRAND = re.compile(
    r"g[üϋ]\b|bigham|knorr|philadelphia|(?<!tenderstem)[™®]|unconventional|mccain|tony's|slooow|carr's|pigs with|bundle|\btest\b|"
    r"\bbol\b|baileys|belazu|biona|flora original|ford farm|guinness|linda mccartney|little dish|maldon|new covent garden|"
    r"northern dough|patak|paxo|paramount|re:nourish|steve's leaves|coconut collaborative|vivera|waffle amour|wine box|sample pack|"
    r"gap filler|fruit bag|do not use|wooden spoon|coccinela|leucasia|liber tertius|arco de la vega|benito pedro|attivo vino|"
    r"sangiovese|chardonnay|vinamar|\bthis[™]", re.I)
kept = [r for r in data if not BRAND.search(r['title']) and not any(BRAND.search(i['name']) for i in r['ingredients'])]

MAP = {'milk': 'milk', 'egg': 'egg', 'gluten': 'gluten', 'wheat': 'wheat', 'celery': 'celery', 'mustard': 'mustard',
       'sesame': 'sesame', 'sulphites': 'sulphites', 'soya': 'soy', 'peanuts': 'peanut', 'nuts': 'tree_nut',
       'almonds': 'tree_nut', 'walnuts': 'tree_nut', 'pecan_nuts': 'tree_nut', 'fish': 'fish', 'crustaceans': 'crustacean_shellfish',
       'molluscs': 'molluscs', 'lupin': 'lupin', 'barley': 'gluten', 'oats': 'gluten', 'rye': 'gluten'}

def wilson(k, n, z=1.96):
    if not n:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)

tp, fn, fp = (collections.Counter() for _ in range(3))
misses, safe = [], 0
for r in kept:
    ours = {e['allergen'] for e in detect([i['name'] for i in r['ingredients']]) if e['presence'] == 'contains'}
    gold = {MAP[t] for t in r['allergens'] if t in MAP}
    for a in gold:
        (tp if a in ours else fn)[a] += 1
    for a in ours - gold:
        fp[a] += 1
    for a in gold - ours:
        misses.append({'recipe': r['title'], 'url': r['url'], 'allergen': a,
                       'hellofresh_ingredients': '; '.join(i['name'] for i in r['ingredients'] if a in {MAP.get(t) for t in i['allergens']})})
    safe += gold <= ours

rows = []
for a in sorted(set(tp) | set(fn)):
    g = tp[a] + fn[a]
    lo, hi = wilson(tp[a], g)
    rows.append({'allergen': a, 'labelled': g, 'caught': tp[a], 'missed': fn[a], 'recall': f'{tp[a] / g:.1%}',
                 'ci95': f'{lo:.1%}-{hi:.1%}', 'flagged_not_labelled': fp[a]})
G, T = sum(tp.values()) + sum(fn.values()), sum(tp.values())
lo, hi = wilson(T, G)
summary = {'sitemap_urls': 17014, 'fetched': len(data), 'branded_excluded': len(data) - len(kept), 'recipes_scored': len(kept),
           'labelled_allergens': G, 'caught': T, 'recall': T / G, 'recall_ci95': [lo, hi],
           'recipes_all_labelled_allergens_caught': safe, 'flagged_not_labelled': sum(fp.values())}
json.dump(summary, open(D / 'summary.json', 'w'), indent=1)
for name, rs in (('per_allergen.csv', rows), ('misses.csv', misses)):
    with open(D / name, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rs[0])); w.writeheader(); w.writerows(rs)

tab = '\n'.join(['| Allergen | Labelled | Caught | Recall | 95% CI | Flagged, not labelled |', '|---|---:|---:|---:|---|---:|'] +
                [f"| {r['allergen']} | {r['labelled']} | {r['caught']} | {r['recall']} | {r['ci95']} | {r['flagged_not_labelled']} |" for r in rows])
sec = f'''
## 13. Allergen detection against HelloFresh UK declarations

**Source.** HelloFresh UK recipe pages (https://www.hellofresh.co.uk/recipes, robots.txt allows recipe pages). Each page lists its ingredients and a recipe-level allergen declaration (milk, egg, gluten, wheat, celery, mustard, sesame, sulphites, soya, peanuts, tree nuts, fish, crustaceans, molluscs; cross-contact "traces of" entries are separate and not scored). The sitemap lists {summary['sitemap_urls']:,} recipe URLs.

**Sample.** A seeded random draw (seed 2) of sitemap URLs, fetched at about one page per 4 s, first listed serving size, {summary['fetched']:,} recipes collected (`results/hellofresh_allergens/sample.json`, scraper `experiments/hellofresh_scrape.py`). URLs of 184 recipes fetched in two earlier pulls are not in this sample. Recipes that contain a branded product (named brand, trademark sign, branded wine box, bundles and add-on packs) are excluded because a brand's formulation cannot be read from its name: {summary['branded_excluded']} excluded, **{summary['recipes_scored']:,} scored**. Variants of one dish count separately.

**Method.** The production keyword and ontology detector (`detect_allergen_evidence_from_names`) runs on the ingredient names only, with no HelloFresh allergen annotation. Only *contains* results count as a hit; *possible* does not. HelloFresh's labels are mapped to our allergen names (nuts, almonds, walnuts and pecans to tree nut; barley, oats and rye to gluten).

**Result (final).** {summary['caught']:,} of {summary['labelled_allergens']:,} labelled allergen occurrences found: **recall {summary['recall']:.1%}** (95% Wilson CI {lo:.1%} to {hi:.1%}). All declared allergens were found in {summary['recipes_all_labelled_allergens_caught']:,} of {summary['recipes_scored']:,} recipes ({summary['recipes_all_labelled_allergens_caught'] / summary['recipes_scored']:.1%}).

{tab}

**Reading.**
- The last column counts allergens we flag that HelloFresh does not declare ({summary['flagged_not_labelled']:,} in total, mostly celery, egg, wheat and gluten). Most come from stock, broth and paste products, which our rules warn on by design (over-warning is the safe direction); HelloFresh's declarations for the same products are narrower. Part of this column is also genuine HelloFresh label gaps (for example butter and cream not tagged milk on some pages). We do not report precision for this reason.
- Lowest recall: sulphites, soy and mustard. The misses are red wine vinegar (we mark it *possible*), curry pastes and powders and dressings whose mustard content varies by recipe, and soy in pastes and sauces. Full list: `results/hellofresh_allergens/misses.csv`.
- Unit of analysis is the recipe-level allergen occurrence; one recipe contributes several.

**Limits.**
1. Our detector sees only the ingredient name, so a product whose allergens depend on its formulation can be missed or over-warned.
2. Branded products are excluded, so this is not a measure on ready meals or branded foods.
3. UK recipes, English only; one retailer.
4. Cross-contact and "may contain" statements are not scored.
5. Labels were not audited by hand; where HelloFresh omits a real allergen we count our correct flag as not labelled.

**Files.** `results/hellofresh_allergens/` (`sample.json`, `summary.json`, `per_allergen.csv`, `misses.csv`), `experiments/hellofresh_scrape.py`, `experiments/hellofresh_allergens.py`.
'''
print(sec)
print(json.dumps(summary, indent=1))
