"""Utilities for retrieving recipe metadata from Neo4j."""

from __future__ import annotations

import re
from typing import Any, Dict

try:
    from langchain.tools import tool as _tool_decorator
except ImportError:  # pragma: no cover - optional dependency for LangChain integrations
    _tool_decorator = None

from recipe_wrangler.utils.neo4j_utils import run_query
from recipe_wrangler.utils.recipe_status import NEO4J_NOT_DISABLED



_RECIPE_INFO_QUERY = """
// Purpose: Fetch recipe metadata from Neo4j (title, ingredients, instructions, duration, serves, tags).

MATCH (r:Recipe)
WHERE ({match_predicate}) AND {status_predicate}

// -------- ingredients (format decimals -> common fractions) --------
OPTIONAL MATCH (r)-[rel:HAS_INGREDIENT]->(i:Ingredient)
WITH r, i, rel,
    COALESCE(rel.measurement, '') AS meas,
    COALESCE(rel.unit, '') AS unit
WITH r, i, meas, unit,
    toFloat(CASE WHEN meas = '' THEN NULL ELSE meas END) AS qty
WITH r, i, meas, unit, qty,
    CASE WHEN qty IS NULL THEN NULL ELSE toInteger(floor(qty)) END AS whole,
    CASE WHEN qty IS NULL THEN NULL ELSE (qty - toInteger(floor(qty))) END AS frac
WITH r, i, meas, unit, whole,
    CASE
        WHEN frac IS NULL THEN NULL
        WHEN abs(frac - 0.125) < 0.01 THEN '1/8'
        WHEN abs(frac - 0.25)  < 0.01 THEN '1/4'
        WHEN abs(frac - 0.333) < 0.02 THEN '1/3'
        WHEN abs(frac - 0.5)   < 0.01 THEN '1/2'
        WHEN abs(frac - 0.666) < 0.02 THEN '2/3'
        WHEN abs(frac - 0.75)  < 0.01 THEN '3/4'
        ELSE NULL
    END AS fracTxt
WITH r, i, meas, unit,
    CASE
        WHEN fracTxt IS NULL AND (whole IS NULL OR unit = '') THEN meas
        ELSE trim(
            CASE
                WHEN fracTxt IS NULL THEN toString(whole)
                WHEN whole = 0 THEN fracTxt
                ELSE toString(whole) + ' ' + fracTxt
            END + CASE WHEN unit = '' THEN '' ELSE ' ' + unit END
        )
    END AS pretty
WITH r, i, meas, unit, pretty
ORDER BY i.name
WITH r, collect({
    name: i.name,
    quantity: CASE WHEN meas = '' THEN NULL ELSE meas END,
    unit: CASE WHEN unit = '' THEN NULL ELSE unit END,
    measurement: pretty
}) AS ingredients
OPTIONAL MATCH (r)-[original_rel:HAS_INGREDIENT_ORIGINAL]->(original:Ingredients_original)
WITH r, ingredients, original_rel, original
ORDER BY coalesce(original_rel.position, 2147483647)
WITH r, ingredients,
     [value IN collect(coalesce(original.original_text, original.name))
      WHERE value IS NOT NULL AND trim(toString(value)) <> ""] AS original_ingredients
OPTIONAL MATCH (r)-[:HAS_TAG]->(t:Tag)
WITH r, ingredients, original_ingredients,
     collect(distinct t.name) AS raw_tags,
     collect(distinct CASE WHEN t.category = 'dish-type' THEN t.name END) AS raw_dish_types
RETURN
  r AS recipe,
  ingredients,
  original_ingredients,
  [tag IN raw_tags WHERE tag IS NOT NULL AND trim(toString(tag)) <> ""] AS tags,
  [dt IN raw_dish_types WHERE dt IS NOT NULL AND trim(toString(dt)) <> ""] AS dish_types
"""


def _record_to_recipe_dict(record: Dict[str, Any]) -> Dict[str, Any]:
    recipe_node = record["recipe"]
    recipe_props = dict(recipe_node)

    raw_instructions = recipe_props.get("instructions")
    if isinstance(raw_instructions, list):
        instructions = raw_instructions
    elif isinstance(raw_instructions, str):
        instructions = [step.strip() for step in raw_instructions.split("\n") if step.strip()]
    else:
        instructions = []

    raw_tags = record.get("tags")
    tags = []
    if isinstance(raw_tags, list):
        tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]

    raw_dish_types = record.get("dish_types")
    dish_types: list[str] = []
    if isinstance(raw_dish_types, list):
        dish_types = [str(dt).strip() for dt in raw_dish_types if str(dt).strip()]

    raw_diet_tags = record.get("diet_tags")
    diet_tags: list[str] = []
    if isinstance(raw_diet_tags, list):
        diet_tags = [str(dt).strip() for dt in raw_diet_tags if str(dt).strip()]

    raw_ingredients = record.get("ingredients") or []
    ingredients: list[dict[str, Any]] = []
    for item in raw_ingredients:
        if not isinstance(item, dict):
            continue
        normalized = dict(item)
        quantity = normalized.get("quantity")
        if isinstance(quantity, str):
            q_text = quantity.strip()
            # Some rows persist "measurement" as "1.0 tbsp". Keep quantity numeric when possible.
            match = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\b", q_text)
            if match:
                normalized["quantity"] = match.group(1)
        ingredients.append(normalized)

    return {
        "recipe_id": recipe_props.get("recipe_id") or recipe_props.get("id"),
        "title": recipe_props.get("title"),
        "url": recipe_props.get("url"),
        "source": recipe_props.get("source"),
        "source_id": recipe_props.get("source_id"),
        "expert_recipe": bool(recipe_props.get("expert_recipe", False)),
        "image_url": recipe_props.get("image_url"),
        "edited": recipe_props.get("edited"),
        "status": str(recipe_props.get("status") or "active"),
        "disabled_reason": recipe_props.get("disabled_reason"),
        "tags": tags,
        "dish_types": dish_types,
        "diet_tags": diet_tags,
        "ingredients": ingredients,
        "original_ingredients": [
            str(value).strip()
            for value in (record.get("original_ingredients") or [])
            if str(value).strip()
        ],
        "instructions": instructions,
        "duration": recipe_props.get("duration"),
        "serves": recipe_props.get("serves"),
        "cost_category": recipe_props.get("cost_category"),
    }


def fetch_recipe_info(
    recipe_title: str | None = None,
    recipe_id: str | None = None,
    include_disabled: bool = False,
) -> Dict[str, Any]:
    """Fetch recipe metadata by title or recipe_id property.

    Disabled (soft-deleted) recipes are excluded unless ``include_disabled``
    is set — the console passes it so admins can inspect and re-enable them.
    """

    if recipe_id is None and recipe_title is not None:
        import re
        if re.match(r"^[0-9a-f]{10}$", recipe_title.strip()):
            recipe_id = recipe_title.strip()
            recipe_title = None

    if recipe_id is not None:
        # Some graphs store `id` as numeric while API calls provide string ids.
        # Compare via toString() so by-id lookups work across both schemas.
        match_predicate = "toString(r.recipe_id) = $recipe_id OR toString(r.id) = $recipe_id"
        params = {"recipe_id": str(recipe_id)}
    elif recipe_title is not None:
        match_predicate = "toLower(r.title) = toLower($recipe_title)"
        params = {"recipe_title": recipe_title}
    else:
        return {}

    status_predicate = "true" if include_disabled else NEO4J_NOT_DISABLED
    query = (
        _RECIPE_INFO_QUERY
        .replace("{match_predicate}", match_predicate)
        .replace("{status_predicate}", status_predicate)
    )
    result = run_query(query, params)
    if not result:
        return {}

    recipe = _record_to_recipe_dict(result[0])
    return recipe


def fetch_recipe_info_by_id(recipe_id: str, include_disabled: bool = False) -> Dict[str, Any]:
    """Fetch recipe metadata by recipe_id property."""
    from recipe_wrangler.repositories.matching_store import inline_for

    inline = inline_for(recipe_id)
    if inline:
        return dict(inline['recipe'])
    return fetch_recipe_info(recipe_id=recipe_id, include_disabled=include_disabled)


_RECIPE_INFO_BULK_QUERY = """
UNWIND $ids AS rid
MATCH (r:Recipe)
WHERE (toString(r.recipe_id) = rid OR toString(r.id) = rid) AND {status_predicate}

OPTIONAL MATCH (r)-[rel:HAS_INGREDIENT]->(i:Ingredient)
WITH rid, r, i, rel,
    COALESCE(rel.measurement, '') AS meas,
    COALESCE(rel.unit, '') AS unit
WITH rid, r, i, meas, unit,
    toFloat(CASE WHEN meas = '' THEN NULL ELSE meas END) AS qty
WITH rid, r, i, meas, unit, qty,
    CASE WHEN qty IS NULL THEN NULL ELSE toInteger(floor(qty)) END AS whole,
    CASE WHEN qty IS NULL THEN NULL ELSE (qty - toInteger(floor(qty))) END AS frac
WITH rid, r, i, meas, unit, whole,
    CASE
        WHEN frac IS NULL THEN NULL
        WHEN abs(frac - 0.125) < 0.01 THEN '1/8'
        WHEN abs(frac - 0.25)  < 0.01 THEN '1/4'
        WHEN abs(frac - 0.333) < 0.02 THEN '1/3'
        WHEN abs(frac - 0.5)   < 0.01 THEN '1/2'
        WHEN abs(frac - 0.666) < 0.02 THEN '2/3'
        WHEN abs(frac - 0.75)  < 0.01 THEN '3/4'
        ELSE NULL
    END AS fracTxt
WITH rid, r, i, meas, unit,
    CASE
        WHEN fracTxt IS NULL AND (whole IS NULL OR unit = '') THEN meas
        ELSE trim(
            CASE
                WHEN fracTxt IS NULL THEN toString(whole)
                WHEN whole = 0 THEN fracTxt
                ELSE toString(whole) + ' ' + fracTxt
            END + CASE WHEN unit = '' THEN '' ELSE ' ' + unit END
        )
    END AS pretty
WITH rid, r, i, meas, unit, pretty
ORDER BY i.name
WITH rid, r, collect({
    name: i.name,
    quantity: CASE WHEN meas = '' THEN NULL ELSE meas END,
    unit: CASE WHEN unit = '' THEN NULL ELSE unit END,
    measurement: pretty
}) AS ingredients
OPTIONAL MATCH (r)-[:HAS_TAG]->(t:Tag)
WITH rid, r, ingredients,
     collect(distinct t.name) AS raw_tags,
     collect(distinct CASE WHEN t.category = 'dish-type' THEN t.name END) AS raw_dish_types,
     collect(distinct CASE WHEN t.category IN ['dietary','dietary_option'] THEN t.name END) AS raw_diet_tags
RETURN
  rid AS lookup_id,
  r AS recipe,
  ingredients,
  [tag IN raw_tags WHERE tag IS NOT NULL AND trim(toString(tag)) <> ""] AS tags,
  [dt IN raw_dish_types WHERE dt IS NOT NULL AND trim(toString(dt)) <> ""] AS dish_types,
  // Same two categories the Elasticsearch projection reads, so a recipe's diet
  // tags mean the same thing whichever store answered. A consumer that filters
  // on `vegetarian` needs to be able to CHECK `vegetarian` on the result, and
  // until now the card carried no way to.
  [d IN raw_diet_tags WHERE d IS NOT NULL AND trim(toString(d)) <> ""] AS diet_tags
"""


def fetch_recipe_info_by_ids(
    recipe_ids: list[str],
    include_disabled: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """Bulk fetch recipe metadata by a list of recipe_ids. Returns {lookup_id: data}."""

    if not recipe_ids:
        return {}

    ids = [str(rid) for rid in recipe_ids if rid]
    if not ids:
        return {}

    status_predicate = "true" if include_disabled else NEO4J_NOT_DISABLED
    query = _RECIPE_INFO_BULK_QUERY.replace("{status_predicate}", status_predicate)
    rows = run_query(query, {"ids": ids})
    if not rows:
        return {}

    result: Dict[str, Dict[str, Any]] = {}
    for record in rows:
        # `run_query` returns neo4j Record objects, and always has. The old
        # guard here — `if isinstance(record, dict)` — was false for every
        # row ever returned, so this function yielded {} for ids that exist,
        # the details endpoint answered 200 with empty results, and every
        # enrichment consumer downstream (day nutrition chips, "lighter"
        # verification, the weekly calorie tracker) silently saw no data.
        # Record supports dict(); normalise once and read from that.
        data = record if isinstance(record, dict) else dict(record)
        lookup_id = data.get("lookup_id")
        if not lookup_id:
            continue
        result[str(lookup_id)] = _record_to_recipe_dict(data)
    return result


if _tool_decorator is not None:
    fetch_recipe_info_tool = _tool_decorator(fetch_recipe_info)
else:  # pragma: no cover - runtime fallback when LangChain isn't installed
    fetch_recipe_info_tool = None


if __name__ == "__main__":
    info = fetch_recipe_info("No Knead French Bread")
    from pprint import pprint

    pprint(info)
