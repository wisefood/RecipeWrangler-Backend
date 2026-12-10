"""Nutrition profiles as they appear on a catalog document.

One definition, two callers. The corpus rebuild loads every profile in a single
Postgres pass; the per-recipe commit loads one. They must produce byte-identical
documents or a rebuild would silently rewrite what a create had just written —
so the shaping lives here and the loading strategy lives with each caller.

The flat ``nutri_score_<region>`` fields support regional filtering and display.
Profile availability itself is expressed by Elasticsearch's ``has_profile``
projection, derived from PostgreSQL rows rather than inferred from one region.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from recipe_wrangler.catalog import sources as S

# Nutrition sources that get their own flat score fields on the document.
# Keyed by the Postgres `nutrition_source` value, valued by the field suffix.
# The 4 supported sources (3 regional + 1 global) per 2026-08-21 decision — USDA
# dropped (see TODO.md "ACTIVE ROADMAP" #2), Slovenian uses the full-word suffix
# `slovenian` (not `si`) so `nutri_score_slovenian` is the only Slovenian field,
# no `_si` duplicate.
FLAT_REGIONS: dict[str, str] = {
    "eu": "eu",
    "irish": "ie",
    "hungarian": "hu",
    "slovenian": "slovenian",
}


def _clean(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _float(value: object) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _public_cost_facet(debug: object) -> list[dict[str, Any]] | None:
    """Read the safe regional public facets from the detailed cost trace."""

    if not isinstance(debug, Mapping):
        return None
    # The profiling pipeline nests it under "profiling"; backfilled rows hold it at the top level.
    cost_profile = debug.get("cost_profile") or (debug.get("profiling") or {}).get("cost_profile")
    if not isinstance(cost_profile, Mapping):
        return None
    raw = cost_profile.get("cost_facet")
    raw_facets = raw if isinstance(raw, list) else [raw]
    if not raw_facets:
        return None

    def contributor(value: object) -> dict[str, Any] | None:
        if not isinstance(value, Mapping):
            return None
        ingredient = _clean(value.get("ingredient"))
        if not ingredient:
            return None
        item = {
            "ingredient": ingredient,
            "matched_product": _clean(value.get("matched_product")) or None,
            "price_scope": _clean(value.get("price_scope")) or None,
            "price_class": _clean(value.get("price_class")) or None,
            "cost_contribution_pct": _float(value.get("cost_contribution_pct")),
        }
        return {key: item_value for key, item_value in item.items() if item_value is not None}

    facets: list[dict[str, Any]] = []
    for value in raw_facets:
        if not isinstance(value, Mapping):
            continue
        contributors = [
            item
            for item_value in value.get("contributors") or []
            if (item := contributor(item_value)) is not None
        ]
        facet = {
            # Read old persisted EU facets during the migration, but always
            # project the new region-array shape.
            "region": _clean(value.get("region") or value.get("reference_region")) or "EU",
            "category": _clean(value.get("category")) or None,
            "category_code": (
                int(value["category_code"])
                if value.get("category_code") is not None else None
            ),
            "status": _clean(value.get("status")) or None,
            "priced_weight_coverage": _float(
                value.get("priced_weight_coverage", value.get("price_coverage"))
            ),
            "priced_ingredient_coverage": _float(
                value.get(
                    "priced_ingredient_coverage",
                    value.get("ingredient_price_coverage"),
                )
            ),
            "priced_ingredient_count": int(value.get("priced_ingredient_count") or 0),
            "ingredient_count": int(value.get("ingredient_count") or 0),
            "contributors": contributors,
            "explanation": _clean(value.get("explanation")) or None,
        }
        facets.append({key: item for key, item in facet.items() if item is not None})
    return facets or None


def profile_summary(row: Any, *, nutri_label) -> dict[str, Any]:
    """Shape one Postgres profile row into a `profiles[]` entry."""
    score = row["nutri_score"] if isinstance(row["nutri_score"], dict) else {}
    label = nutri_label(score.get("nutri_score") or score.get("label"))
    source = S.resolve(row["source"])
    nutrition_source = _clean(row["nutrition_source"])
    summary = {
        "nutrition_source": nutrition_source,
        "region": nutrition_source,
        "nutri_score": label,
        "nutri_color": _clean(score.get("color")) or None,
        "nutri_points": _float(score.get("score")),
        "sust_per_serving": _float(row["total_sustainability_per_serving"]),
        "pipeline_version": _clean(row["pipeline_version"]) or None,
        "computed_at": (
            row["computed_at"].isoformat() if row["computed_at"] else None
        ),
        "is_ground_truth": bool(
            source and nutrition_source in source.ground_truth_nutrition_sources
        ),
    }
    debug = row.get("nutrition_profiling_debug") if hasattr(row, "get") else None
    cost = _public_cost_facet(debug)
    if cost:
        # Private transport key: apply_profiles lifts this once to doc.cost and
        # removes it from the public profiles[] array.
        summary["_cost"] = cost
    return summary


def apply_profiles(doc: dict[str, Any], profiles: list[dict[str, Any]]) -> None:
    """Attach profiles and their derived fields to a document, in place.

    A no-op for a recipe with no profiles, which is a legitimate state — an
    unprofiled recipe is still a recipe. It simply will not surface in browse
    until profiling runs, which is the behaviour browse intends.
    """
    if not profiles:
        return

    from recipe_wrangler.catalog.entities import NUTRI_RANKS

    ordered = sorted(
        profiles,
        key=lambda profile: (profile.get("nutrition_source") != "eu",),
    )
    cost = next((profile.get("_cost") for profile in ordered if profile.get("_cost")), None)
    doc["profiles"] = [
        {key: value for key, value in profile.items() if key != "_cost"}
        for profile in profiles
    ]
    if cost:
        doc["cost"] = cost
    doc["nutrition_sources"] = sorted(
        {p["nutrition_source"] for p in profiles if p["nutrition_source"]}
    )
    doc["regions_available"] = doc["nutrition_sources"]

    ranks = [p["nutri_score"] for p in profiles if p["nutri_score"]]
    if ranks:
        doc["best_nutri_rank"] = min(NUTRI_RANKS[label] for label in ranks)

    for profile in profiles:
        region = FLAT_REGIONS.get(profile["nutrition_source"])
        if region and profile["nutri_score"]:
            doc[f"nutri_score_{region}"] = profile["nutri_score"]
            if profile["nutri_color"]:
                doc[f"nutri_color_{region}"] = profile["nutri_color"]
            if profile["nutri_points"] is not None:
                doc[f"nutri_points_{region}"] = profile["nutri_points"]
        sust = profile.get("sust_per_serving")
        if sust is not None:
            doc.setdefault("sust_per_serving", sust)

    doc["has_ground_truth_nutrition"] = any(p["is_ground_truth"] for p in profiles)

    newest = max((p["computed_at"] for p in profiles if p["computed_at"]), default=None)
    if newest:
        doc["profiled_at"] = newest


PROFILE_COLUMNS = (
    "recipe_id, nutrition_source, source, nutri_score, "
    "total_sustainability_per_serving, pipeline_version, computed_at, "
    "nutrition_profiling_debug"
)


def load_profiles_for(recipe_id: str, *, nutri_label) -> list[dict[str, Any]]:
    """Every profile Postgres holds for one recipe.

    The single-recipe counterpart to the rebuild's full-table scan. Failure is
    swallowed and logged by the caller rather than raised: a projection that
    fails because nutrition is briefly unavailable would leave the recipe out
    of search entirely, which is strictly worse than one without a score.
    """
    from sqlalchemy import text

    from recipe_wrangler.utils.nutrition_postgres import _get_config, get_connection

    table = _get_config()["profiles_table"]
    with get_connection() as conn:
        rows = conn.execute(
            text(
                f'SELECT {PROFILE_COLUMNS} FROM "{table}" WHERE recipe_id = :rid'
            ),
            {"rid": recipe_id},
        ).mappings()
        return [profile_summary(row, nutri_label=nutri_label) for row in rows]


# --------------------------------------------------------------------------- #
# Per-serving macros.
#
# Elasticsearch carries a Nutri-Score but not the macros, so these stay a
# Postgres read whichever store supplied the recipe. Public and living here
# because three callers need them — the FoodChat candidate path, the meal
# planner, and the plan-nutrition attachment — and two of them were reaching
# across packages for a private name, which is the usual sign that something
# is in the wrong module rather than that the underscore should be ignored.
# --------------------------------------------------------------------------- #
# The same nutrient may be keyed either way depending on which pipeline wrote
# the trace. Trying both is what stops a macro filter silently passing every
# recipe because it read `None` for all of them.
NUTRIENT_KEYS: dict[str, tuple[str, ...]] = {
    "calories": ("energy_kcal", "calories"),
    "protein_g": ("protein_g",),
    "carbs_g": ("carbohydrate_g", "carbs_g"),
    "fat_g": ("fat_g",),
    # Carried because the client's macro breakdown shows four segments. Without
    # it every meal card had to fetch the whole recipe again just to fill in one
    # number — 21 extra requests to render a weekly plan, for data the plan
    # response was already most of the way to containing.
    "fiber_g": ("fiber_g", "fibre_g", "dietary_fiber_g"),
}


def per_serving(
    raw: dict[str, Any] | None, serves: Any = None
) -> dict[str, float | None] | None:
    """Per-serving macros from a Postgres nutrition row.

    The row stores ``total_nutrients`` for the whole recipe and, when the
    profiler knew the serving count, ``total_nutrients_per_serving``. It does
    NOT store the serving count it used, so a row missing the per-serving block
    cannot be divided without one being supplied.

    This used to fall back to ``total_nutrients`` and return it unchanged,
    which handed the meal planner a whole recipe's macros as one plate's --
    a loaf of bread arriving as 1,670 kcal instead of 240. Falling back is the
    one thing it must not do: a macro that is wrong by the serving count is
    worse than a macro nobody has.
    """
    if not raw:
        return None
    # An explicitly unavailable per-serving result must never display batch totals.
    if 'total_nutrients_per_serving' in raw and raw['total_nutrients_per_serving'] is None:
        return None

    nutrients = raw.get("total_nutrients_per_serving")
    divisor = 1.0
    if not isinstance(nutrients, dict) or not nutrients:
        totals = raw.get("total_nutrients")
        if not isinstance(totals, dict) or not totals:
            return None
        try:
            servings = float(serves)
        except (TypeError, ValueError):
            return None
        if servings <= 0:
            return None
        nutrients = totals
        divisor = servings

    def pick(*keys: str) -> float | None:
        for key in keys:
            value = nutrients.get(key)
            if value is not None:
                try:
                    return float(value) / divisor
                except (TypeError, ValueError):
                    pass
        return None

    return {name: pick(*keys) for name, keys in NUTRIENT_KEYS.items()}


def within_targets(macros: dict[str, float | None] | None, profile: Any) -> bool:
    """Whether a recipe meets the macro targets.

    An unprofiled recipe passes. Excluding it would silently restrict the plan
    to profiled recipes whenever any target is set, which is a different filter
    from the one the member asked for.

    A missing individual macro also passes, for the same reason: "we do not know
    this recipe's protein" is not "this recipe fails the protein target".
    """
    if not profile or macros is None:
        return True

    bounds = (
        ("calories", profile.min_calories, profile.max_calories),
        ("protein_g", profile.min_protein_g, profile.max_protein_g),
        ("carbs_g", profile.min_carbs_g, profile.max_carbs_g),
        ("fat_g", profile.min_fat_g, profile.max_fat_g),
    )
    for name, low, high in bounds:
        value = macros.get(name)
        if value is None:
            continue
        if low is not None and value < low:
            return False
        if high is not None and value > high:
            return False
    return True
