# HUMMUS protocol (written 3 Dec 2026, before our system was run on HUMMUS)

## Hypothesis
On HeASe's catalogue and queries, health-first retrieval gains more WHO score than HeASe retrieval ranked by WHO score.

## Primary test
Pooled 300 queries, k=1. Gain = WHO score of the suggestion minus WHO score of the query (higher is healthier). Paired difference (health-first minus baseline) on queries both answer. Confirmed only if the 95% query bootstrap interval is above 0 (10,000 resamples, seed 20261203). Run once; the result is reported whatever it is.

## Data (checksums in SHA256SUMS)
- Catalogue: `data/final_recipes_set.csv`, 93,748 recipes, from `DonatoFe11/SustainaMeal_Case_Study` (the address HeASe's notebook downloads). The paper states 100,870; the other copy of the file is missing from its server.
- Queries: the released 100 low-sustainability, 100 medium-sustainability and 100 high-health recipes (300, no repeats).
- `data/experiment_results.json`: HeASe's released outputs.

## Common rules (both systems)
Both systems search the same 93,748 recipes (HeASe's released top-100 lists reproduce exactly on this file). Each system first takes its own top 100; the rules below then apply inside those 100.
- Exclude the query, candidates with the same title (ignoring case), and near-duplicates (ingredient-name Jaccard of at least 0.7).
- A candidate is eligible only if its WHO score is strictly higher than the query's. No eligible candidate: no answer.
- Rank by WHO score, then by the system's own similarity.
- No quality, allergen or diet filter (not available for this catalogue).

## Systems
**Health-first (ours).** Top 100 by 0.5 ingredient + 0.3 nutrition + 0.2 title similarity; no dish gate, no floor. Weights and formulas as in round 3, nothing tuned. Changes forced by the data:
- Ingredients: TF-IDF over the set of `ingredient_food_kg_names`, equal weight per name (no grams). Salt and water names dropped as before; the minor-oil rule needs grams and is not applied.
- Nutrition: protein, carbohydrate and fat energy shares and log energy per 100 g (calories / serving size), z-scored, unit length, cosine clipped to 0..1. Serving size of 0 or less (18 recipes): the density feature takes the catalogue mean.
- Title: same TF-IDF as before.
- No ingredient names (about 19% of the catalogue, 62 queries): ingredient similarity is 0, and the near-duplicate overlap rule cannot fire.

**Baseline (HeASe retrieval).** As in their code: titles de-duplicated and untagged recipes removed; 6 nutrients as in their released runs on these queries (calories, total fat, sodium, fibre, sugars, protein), z-scored over the catalogue, cosine; candidates are filtered as in their code: the query's tags that are in their list of 19 course tags are matched as substrings of each recipe's tag string (so `rice` and `pasta` also match `pasta-rice-and-grains`), at least one match; top 100; query found by id, not by their title encoder.
- Changes from HeASe: ranking by WHO score alone (theirs is 0.7 sustainability + 0.3 WHO), and the common rules above.

## Secondary, descriptive
- k=1 and k=10, per query set.
- All 300 queries with "no answer" counted as 0 gain; coverage.
- Percentage WHO increment as in their paper.
- Baseline with the paper's 8 nutrients (adds saturated fat, cholesterol).
- Mean WHO increment over all 100 retrieved neighbours, without the eligibility rule or ranking (compares the candidate pools).
- Ingredient overlap, title similarity (both partly expected by construction), energy per serving.
- Queries with ingredient names only.

## Known before the run, to be disclosed
- Our system has not been run on HUMMUS. Our baseline has: it returns HeASe's released neighbours (6 nutrients, top 100: 300/300 identical sets; top 10: 298; top 1: 299, for both tag-matching settings).
- Mean WHO increment over HeASe's 100 neighbours on their released outputs: low +9.9%, medium +7.6%, high health -4.8%. The paper's Table 5 (+12.7, +69.3, +5.5) is not reproduced.
- Health-first was chosen from earlier rounds on our own catalogue.
- Both systems rank by the score they are evaluated on.
- Results cannot be placed next to the paper's Table 5.

The run script first asserts that its baseline top-100 sets equal the released ones for all 300 queries.

Added before any result: 24 recipes have a bare `nan` entry in their ingredient names; it is ignored (the first run stopped there while loading).
