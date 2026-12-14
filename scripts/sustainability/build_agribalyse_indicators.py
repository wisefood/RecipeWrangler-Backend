"""Write agribalyse_indicators.json: food_key -> [EF single score mPt/kg, land use Pt/kg, water scarcity m3 world-eq deprived/kg],
for the same AGRIBALYSE 3.2 no-preparation records as agribalyse_keys.json (row chosen by matching CO2e, which resolves duplicate names).
Usage: uv run python scripts/sustainability/build_agribalyse_indicators.py"""
import json
from pathlib import Path

from reference_catalogue import REFERENCE_ROOT, food_key
from inspect_sources import xlsx_rows

DATA = Path(__file__).resolve().parents[2] / "src/recipe_wrangler/tools/data"
XLSX = REFERENCE_ROOT / "data/reference-downloads-2026-11-03/agribalyse-3.2-food-products.xlsx"

keys = dict(json.loads((DATA / "agribalyse_keys.json").read_text()))
rows = {}
for index, row in xlsx_rows(XLSX, "Synthese"):
    if index <= 3 or not row.get("A") or row.get("K", "").strip() != "Pas de préparation" or "packaging error" in row.get("F", ""):
        continue
    rows.setdefault(food_key(row["F"].replace(" (packaging fixed)", "")), []).append(row)

out, missing = {}, []
for key, co2 in keys.items():
    row = next((r for r in rows.get(key, []) if abs(float(r["N"]) - co2) < 1e-6), None)
    if row is None:
        missing.append(key)
        continue
    out[key] = [float(row["M"]), float(row["Z"]), float(row["AA"])]
(DATA / "agribalyse_indicators.json").write_text(json.dumps(out, ensure_ascii=False, sort_keys=True))
print(f"{len(out)}/{len(keys)} keys; missing: {missing}")
