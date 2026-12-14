# Nutrition evaluation

Calculated nutrients per recipe, compared with the nutrition panels published with the recipes. Last updated 11 December 2026; repair work through 11 November is listed at the end.

Matching fixes of 11 December 2026 came after the 8 and 10 December figures below. On recipes complete before and after, shares within 20% over all recipes move by 0.2 points or less; details are in [docs/STATUS.md](../../docs/STATUS.md).

## Living labs: final run (8 December 2026)

All three living labs scored once on the same code: commit `30434a9` plus the uncommitted working tree (diff hash `ea42b2bb`), matching release `2026-11-30-v13`. Inputs are the stored ingredient names, gram amounts and line texts. No parsing model is called and nothing is written. Each lab is compared as whole-recipe totals against its reference, so the unsettled Hungarian and Slovenian serving counts do not affect the "within 20%" shares. Typical miss is given per serving.

| Within 20% of reference | Irish (RCSI) | Hungarian (ESSRG) | Slovenian |
|---|---:|---:|---:|
| Recipes | 98 | 148 | 100 |
| Energy | 80% | 97% | 98% |
| Protein | 69% | 99% | 99% |
| Carbohydrate | 71% | 99% | 98% |
| Sugar | 60% | 95% | 92% |
| Fibre | 67% | 95% (37 recipes) | 99% |
| Fat | 50% | 97% | 95% |
| Saturated fat | 34% | 95% | 94% |
| Sodium | 38% | 94% | 91% |
| Typical energy miss | 39 kcal | 8 kcal | 13 kcal |

- **What each lab tests.** Hungarian and Slovenian state every ingredient's food code and grams. Their references are sums over the same kind of food tables, so agreement mostly shows we pick the same foods and add them up correctly. The Irish recipes give household amounts ("2 chicken fillets", "salt to taste"), and SafeFood's values come from Nutritics with cooking and absorption factors that are not published. Only the Irish set tests line reading, weights and food choice together.
- **Hungarian reference.** Computed from the source's own UK-table codes and grams. One recipe is left out: ESSRG_105, whose reference omits its 1,000 g of minestrone. Fibre is scored on 37 recipes only: the reference uses the UK table's AOAC fibre column, which is blank for many foods and was counted as 0. For example, the 80 g of lentils in Lentil pottage carry no fibre in the reference, although the same table gives 8.9 g per 100 g by the other fibre method.
- **Slovenian reference.** The workbook's computed values. Soups are too salty because our beef stock record has 290 mg sodium per 100 g. The Slovenian record of the same name (198 mg) was tried and dropped: it raised energy and still did not reproduce the reference, so the lab used other stock values. Green olives were tried and dropped for the same reason.
- **Irish gaps.** Per-recipe causes are in [STATUS.md](../../docs/STATUS.md), 8 December. Fat: oil partly counted by SafeFood (not provable) 17, their value below their own lines 8, our record 5, marinade 4. Salt: our record 13, stock 8, salt "to taste" counted by us (owner decision) 7.
- **Stored profiles (what the API serves today).** Irish is lower: energy 70%, fat 41%, sodium 24% within 20%. Hungarian is identical. Slovenian is within one point, except sodium at 88%.
- All recipes were used during development.

Per-recipe values and line detail: `analysis/living-lab-eval-2026-12-08/` (local, gitignored); `run.py` and `score.py` reproduce the run.

## HealthyFoods and MyPlate (10 December 2026)

Same method as the living labs (stored names, grams and lines; no parsing model; nothing written). Irish food table.

**MyPlate carbohydrate includes fibre.** US labels report total carbohydrate; the Irish table reports carbohydrate without fibre. MyPlate carbohydrate is therefore scored as our carbohydrate plus our fibre. Without this, 47% of recipes are within 20% (typical bias -17%); with it, 64% (-5%).

Per serving; columns are defined under [How the metrics are defined](#how-the-metrics-are-defined).

| HealthyFoods (5,204) | Median error | % of daily | EU tolerance | Within 20% |
|---|---:|---:|---:|---:|
| Energy | 37 kcal | 1.9% | - | 71% |
| Protein | 1.9 g | 3.7% | 87% | 70% |
| Carbohydrate | 5.1 g | 2.0% | 67% | 57% |
| Sugars | 2.0 g | 2.2% | 87% | 47% |
| Fibre | 1.3 g | 5.2% | 94% | 43% |
| Fat | 2.3 g | 3.3% | 74% | 45% |
| Saturates | 0.8 g | 4.0% | 84% | 35% |
| Sodium | 86 mg | 3.6% | 95% | 34% |

| MyPlate (1,059) | Median error | % of daily | EU tolerance | Within 20% |
|---|---:|---:|---:|---:|
| Energy | 20 kcal | 1.0% | - | 69% |
| Protein | 0.9 g | 1.8% | 84% | 60% |
| Carbohydrate | 2.8 g | 1.1% | 70% | 64% |
| Sugars | 1.0 g | 1.1% | 87% | 50% |
| Fibre | 0.6 g | 2.5% | 94% | 40% |
| Fat | 0.7 g | 1.0% | 80% | 48% |
| Saturates | 0.3 g | 1.3% | 86% | 35% |
| Sodium | 38 mg | 1.6% | 92% | 39% |

**USDA table on MyPlate.** USDA SR Legacy (paper 1 test index) does not close the gap. Only 548 of 1,059 recipes get a complete energy value on it. On the 545 complete on both tables, within 20% (Irish / USDA): energy 69/68%, protein 60/57%, carbohydrate 66/62%, fat 48/51%, saturates 35/47%, sodium 44/37%.

Neither publisher states its composition database. Scripts and per-recipe values: `analysis/hf-myplate-eval-2026-12-10/` (`run.py`, `run_usda.py`, `present.py`).

## How the metrics are defined

- **Median error:** the middle value of the absolute difference from the reference, per serving.
- **% of daily:** the median error as a share of a daily reference intake: energy 2,000 kcal, protein 50 g, carbohydrate 260 g, sugars 90 g, fat 70 g, saturates 20 g (Regulation (EU) No 1169/2011, Annex XIII); sodium 2,400 mg (its 6 g of salt); fibre 25 g (EFSA, not part of the Regulation).
- **Within 20%:** share of recipes whose value is within 20% of the reference.
- **EU tolerance:** share of recipes within the tolerances below, applied to values per 100 g. Small amounts get a fixed margin, larger amounts a percentage. There is no tolerance for energy.

| Nutrient (per 100 g) | Tolerance |
|---|---|
| Carbohydrate, sugars, protein, fibre | below 10 g: ±2 g; 10-40 g: ±20%; above 40 g: ±8 g |
| Fat | below 10 g: ±1.5 g; 10-40 g: ±20%; above 40 g: ±8 g |
| Saturates | below 4 g: ±0.8 g; 4 g and above: ±20% |
| Sodium | below 0.5 g: ±0.15 g; 0.5 g and above: ±20% |

Source: European Commission, Health and Consumers Directorate-General, *Guidance document for competent authorities for the control of compliance with EU legislation on: Regulation (EU) No 1169/2011 [...] with regard to the setting of tolerances for nutrient values declared on a label*, December 2012, Table 1. [Copy hosted by the Food Safety Authority of Ireland](https://www.fsai.ie/getmedia/71c87819-77a7-4bf2-b741-2f11cf019c2d/EU-guidance-tolerances.pdf).

Example: the reference says 1 g saturates and we calculate 1.4 g. This is 40% off, so it misses "within 20%", but passes the EU tolerance (±0.8 g).

Limits of using it here:

- The tolerances were set for comparing a food label with laboratory analysis, not two recipe calculations. We borrow them as a yardstick for "close enough"; the document has no formal legal status. FoodBench-QA scores with the same rule.
- Per 100 g is estimated from the summed weight of the raw ingredients, not the cooked dish.
- The scoring code treats exactly 10 g as "below 10 g".

## Living labs in the same format

The 8 December final run above, per serving. Hungarian and Slovenian serving counts are not settled, so their median errors are indicative; the two percentage columns on the right do not depend on servings.

| Irish, RCSI (98) | Median error | % of daily | EU tolerance | Within 20% |
|---|---:|---:|---:|---:|
| Energy | 29 kcal | 1.4% | - | 80% |
| Protein | 1.1 g | 2.2% | 91% | 69% |
| Carbohydrate | 3.2 g | 1.2% | 84% | 71% |
| Sugars | 1.3 g | 1.5% | 97% | 60% |
| Fibre | 0.8 g | 3.0% | 97% | 67% |
| Fat | 1.5 g | 2.1% | 82% | 50% |
| Saturates | 0.4 g | 2.0% | 91% | 34% |
| Sodium | 40 mg | 1.7% | 96% | 38% |

| Hungarian, ESSRG (148) | Median error | % of daily | EU tolerance | Within 20% |
|---|---:|---:|---:|---:|
| Energy | 3 kcal | 0.1% | - | 97% |
| Protein | 0.05 g | 0.1% | 99% | 99% |
| Carbohydrate | 0.25 g | 0.1% | 99% | 99% |
| Sugars | 0.08 g | 0.1% | 99% | 95% |
| Fibre | 0.00 g (37 recipes) | 0.0% | 100% | 95% |
| Fat | 0.03 g | 0.0% | 99% | 97% |
| Saturates | 0.03 g | 0.1% | 100% | 95% |
| Sodium | 0.5 mg | 0.0% | 97% | 94% |

| Slovenian (100) | Median error | % of daily | EU tolerance | Within 20% |
|---|---:|---:|---:|---:|
| Energy | 4 kcal | 0.2% | - | 98% |
| Protein | 0.02 g | 0.0% | 99% | 99% |
| Carbohydrate | 0.23 g | 0.1% | 100% | 98% |
| Sugars | 0.02 g | 0.0% | 99% | 92% |
| Fibre | 0.01 g | 0.0% | 100% | 99% |
| Fat | 0.03 g | 0.0% | 95% | 95% |
| Saturates | 0.09 g | 0.5% | 95% | 94% |
| Sodium | 11 mg | 0.5% | 99% | 91% |

Reproduce: `analysis/hf-myplate-eval-2026-12-10/present_labs.py`.

## Data

| Reference set | Recipes scored (energy) | Reference |
|---|---:|---|
| RCSI (SafeFood, Irish) | 98 | Source workbook panels, per serving |
| HealthyFoods | 4,755 | Published panels, per serving |
| MyPlate | 1,008 | Published panels, per serving |
| SafeFood web | 320 | Published panels, per serving |
| Hungarian (CoFID control) | 68 of 149 | Calculated from the same CoFID table the pipeline matches |
| Slovenian | 100 | Same, per 100 g |

- Panels are source-provided, not laboratory measurements. 111 HealthyFoods and 5 SafeFood panels were removed as unreliable.
- Hungarian and Slovenian agreement only shows the calculation reproduces its source tables. It does not test parsing or weights.
- All recipes are development-exposed.

## Results: mean absolute error per serving (median % error in brackets)

| Nutrient | RCSI | HealthyFoods | MyPlate | SafeFood web |
|---|---|---|---|---|
| Energy kcal | 41.5 (9%) | 61.4 (12%) | 36.1 (13%) | 52.1 (11%) |
| Protein g | 3.13 (10%) | 3.62 (11%) | 2.20 (17%) | n/a |
| Carbs g | 4.83 (11%) | 8.59 (17%) | 6.93 (23%) | n/a |
| Fat g | 2.73 (24%) | 3.75 (23%) | 1.87 (24%) | 3.04 (25%) |
| Sat. fat g | 0.84 (22%) | 1.37 (30%) | 0.73 (29%) | 1.05 (31%) |
| Sugar g | 2.50 (22%) | 3.37 (22%) | 2.09 (21%) | 2.47 (20%) |
| Fibre g | 1.64 (20%) | 2.26 (25%) | 1.20 (24%) | n/a |
| Sodium mg | 121.8 (38%) | 154.5 (32%) | 83.6 (28%) | 193.7 (32%) |

- Strongest: energy, protein, carbs (about 10-13% median error). Weakest: sodium, fat and saturated fat (20-38%).
- RCSI via the actual API, same 98 recipes, before and after the 8 Nov fixes: energy 45.9 -> 41.5, carbs 6.1 -> 4.8, protein 3.4 -> 3.1, sodium 121.0 -> 121.8 (slightly worse).
- Sodium bias on RCSI is +58 mg per serving (stock, "salt to taste"). On SafeFood web it is -21 mg, so the direction differs by set.
- Hungarian and Slovenian: 87-100% of nutrient cells within 20%.

## Files

| File | Contents |
|---|---|
| `data/references.csv` | Reference value per recipe and nutrient (HealthyFoods, MyPlate, SafeFood web) |
| `results/predictions.csv` | Our value for the same cells, with status and absolute error |
| `results/metrics.csv` | MAE, bias, median, P90, within-10/20% shares per dataset and nutrient, all six sets |

RCSI, Hungarian and Slovenian per-recipe values are in `analysis/nutrition-api-e2e-2026-11-08/` and `analysis/nutrition-e2e-2026-11-05/`.

## Repair work, 10-11 November

Baseline fixes for the 576 adaptation recipes are summarised under [Baseline repairs](#baseline-repairs) below. They are not evaluation results. `held-baseline-repair-2026-11-11/` is still in progress.

## Baseline repairs


Data fixes to the stored nutrition profiles of the 576 Living Lab recipes (Irish, Hungarian, Slovenian), so the adaptation work has complete baselines. These are not accuracy evaluations and do not change the results in the README. Each batch was rehearsed with a rollback, tried on one recipe, applied transactionally and read back exactly. No hosted model calls. Full evidence, per-recipe before/after profiles and rollback backups are in `analysis/nutrition-repairs-2026-11-12/<batch>/`.

## Batches

| Batch | What changed | Scope |
|---|---|---|
| unmatched-repair (10 Nov) | 38 of 44 unmatched ingredients matched (aliases, spelling, proxies); 2 total-mass errors fixed | 35 Irish recipes, 41 profiles |
| record-rematch (10 Nov) | Same-food records with missing nutrients replaced by complete ones (for example sea salt now has sodium) | 96 records, 82 profiles |
| source-mass-repair (10 Nov) | Wrong gram amounts replaced with the amount stated in the recipe (4 chicken fillets 4 g -> 520 g) | 18 corrections, 15 recipes, 60 profiles |
| strict-record-fallback (10 Nov) | Same-label record swaps under a strict selector | 28 records, 23 profiles |
| reviewed-fill-refresh (11 Nov) | Existing reviewed estimates applied to missing nutrient values, enabling a Nutri-Score | 47 profiles |
| reviewed-fill-refresh-round2 (11 Nov) | Second pass of the same | 21 profiles |
| occurrence-reconstruction (11 Nov) | Rebuilt 8 Hungarian recipes from the source archive; restored 14 omitted source lines in 12 Irish recipes | 8 + 12 recipes |
| fill-provenance-repair (11 Nov) | Source labels added to 10 stored values; no values changed | 2 profiles |
| score-tolerance-refresh (11 Nov) | Scores recomputed under the existing 2% missing-mass rule | 2 profiles |
| living-lab-gaps (10 Nov) | Read-only list of recipes with incomplete nutrition (superseded) | 219 profiles |

## Effect on the 576-recipe cohort

| Stage | Complete | Incomplete | Minor gaps | Ready for adaptation screening |
|---|---:|---:|---:|---:|
| Start, 10 Nov | 357 | 218 | 1 | – |
| After record-rematch | 369 | 191 | 16 | – |
| After strict fallback | 382 | 174 | 20 | 346 |
| After first fill refresh | 426 | 125 | 25 | – |
| After occurrence reconstruction | 458 | 87 | 31 | 467 (109 held) |

"Ready" means the source text, score context and targets are usable. It is not a successful adaptation.

## Rules applied

- Missing values are never set to zero. Unknown stays unknown (`minor_gaps` only under the 2% missing-mass rule).
- Fills are reviewed estimates with per-value provenance, not measurements.
- Recipe names, source text and servings are never changed. Only the nutrition record, weight or restored line is.

## Still open

- 109 recipes held (36 text disagreements, 36 score contexts, 32 missing text, 4 alignment, 1 repeated line). Work is in `evaluation/nutrition/held-baseline-repair-2026-11-11/`; 19 graph text fixes have been applied there.
- Known wrong matches among the ready recipes: korma cream -> ice cream, passata -> tomato puree, tinned tomatoes -> raw, Cajun spice -> curry powder. Soy sauce and low-salt stock have no record, so sodium is missing.
- A projection worker omits the source-revision stamp on profile activation. It needs a service update.
- Other regional copies of these recipes were not refreshed.
