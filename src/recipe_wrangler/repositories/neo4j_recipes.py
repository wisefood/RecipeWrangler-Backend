"""Neo4j repository adapter for recipe reads and writes."""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from recipe_wrangler.utils.consumer_suitability import (
    GROUP_RULES,
    SUITABILITY_CLASSIFICATION_VERSION,
    SUPPORTED_CONSUMER_GROUPS,
    VEGAN_NAME_EXCLUSIONS,
    VEGETARIAN_NAME_EXCLUSIONS,
    classification_version,
    PESCATARIAN_NAME_EXCLUSIONS,
    keyword_pattern,
    dietary_keyword_evidence,
    dietary_title_evidence,
    mask_diet_alternatives,
)
from recipe_wrangler.utils.food_ontology import (
    ALLERGEN_DETECTION_RULES,
    ALLERGEN_EXCLUSION_REGEXES,
    ALLERGEN_ONTOLOGY_MAPPINGS,
    ALLERGEN_POSSIBLE_KEYWORDS,
    CLASSIFICATION_VERSION,
    FATO_ALLERGEN_CLASS_IRI,
    FATO_ALLERGEN_DECLARATION_CLASS_IRI,
    allergen_name_terms,
)
from recipe_wrangler.utils.diet_tags import DIET_TAG_NAMES, compute_diet_tags
from recipe_wrangler.utils.es_recipe_evidence import allergen_filter_values, diet_gating_allergens, recipe_allergen_fields
from recipe_wrangler.utils.foodon_matching import (
    fetch_label_index,
    keep_food_groups,
    ingredient_link_batches,
    match_ingredient_to_foodon,
    write_link as write_foodon_link,
)
from recipe_wrangler.utils.ingredient_context import contextual_hits, mask_food_lookalikes
from recipe_wrangler.utils.non_food_ingredients import is_unambiguous_non_food_ingredient
from recipe_wrangler.utils.neo4j_utils import driver, run_query
from recipe_wrangler.utils.pipeline_data_pg import load_pipeline_data_or_file
from recipe_wrangler.utils.nutrition_claims import NUTRITION_CLAIM_TAG_NAMES
from recipe_wrangler.utils.recipe_status import NEO4J_NOT_DISABLED, STATUS_DISABLED

logger = logging.getLogger(__name__)

# Process-lifetime cache: the FoodOn label index is ~21k static ontology
# labels that never change at runtime, so fetching it fresh on every recipe
# import would be pure waste. Rebuilt automatically on the next call after
# a process restart, or manually via clear_foodon_label_index_cache() if
# the ontology itself is ever reloaded without restarting the app.
_foodon_label_index_cache: dict[str, str] | None = None


def clear_foodon_label_index_cache() -> None:
    global _foodon_label_index_cache
    _foodon_label_index_cache = None


def replace_recipe_nutrition_claims(recipe_id: str, claims: list[str]) -> None:
    """Replace only rule-derived nutrition-claim edges for one recipe."""
    accepted = [
        name for name in dict.fromkeys(claims) if name in NUTRITION_CLAIM_TAG_NAMES
    ]
    with driver.session() as session:
        session.run(
            """
            MATCH (r:Recipe)
            WHERE r.recipe_id = $recipe_id OR r.id = $recipe_id
            OPTIONAL MATCH (r)-[rel:HAS_TAG]->(old:Tag)
            WHERE old.name IN $claim_names
            WITH r, collect(rel) AS obsolete
            FOREACH (old_rel IN obsolete | DELETE old_rel)
            FOREACH (claim IN $claims |
                MERGE (tag:Tag {name: claim})
                SET tag.category = 'nutrition_claim'
                MERGE (r)-[:HAS_TAG]->(tag)
            )
            """,
            {
                "recipe_id": recipe_id,
                "claim_names": list(NUTRITION_CLAIM_TAG_NAMES),
                "claims": accepted,
            },
        )


def replace_recipe_diet_tags(recipe_id: str, diet_tags: list[str]) -> None:
    """Replace only the diet-named HAS_TAG edges for one recipe.

    The index `diet_tags` are the source of truth (owner decision 28 Nov), so the
    graph edges follow them instead of the other way round — otherwise every
    projection that recomputes `diet_tags` leaves the graph stale again.
    """
    names = {name.lower() for name in DIET_TAG_NAMES}
    accepted = [name for name in dict.fromkeys(diet_tags) if name.lower() in names]
    with driver.session() as session:
        session.run(
            """
            MATCH (r:Recipe)
            WHERE r.recipe_id = $recipe_id OR r.id = $recipe_id
            OPTIONAL MATCH (r)-[rel:HAS_TAG]->(old:Tag)
            WHERE lower(old.name) IN $diet_lower
            WITH r, collect(rel) AS obsolete
            FOREACH (old_rel IN obsolete | DELETE old_rel)
            FOREACH (tag IN $tags |
                MERGE (t:Tag {name: tag})
                SET t.category = 'dietary'
                MERGE (r)-[:HAS_TAG]->(t)
            )
            """,
            {
                "recipe_id": recipe_id,
                "diet_lower": sorted(names),
                "tags": accepted,
            },
        )


def _get_foodon_label_index(session) -> dict[str, str]:
    global _foodon_label_index_cache
    if _foodon_label_index_cache is None:
        synonyms = load_pipeline_data_or_file(
            "foodon_synonyms",
            Path(__file__).resolve().parents[3] / "data/nutrition/matching/vocabularies/foodon_synonyms.json",
        )
        _foodon_label_index_cache = fetch_label_index(session, synonyms)
    return _foodon_label_index_cache

_STATUS_BATCH_SIZE = 5000


SOURCE_COLLECTION_IDS: dict[str, str] = {
    "recipe1m": "urn:rcollection:recipe1m",
    "HealthyFoods": "urn:rcollection:healthyfood",
    "FoodHero": "urn:rcollection:foodhero",
    "Irish_SafeFood": "urn:rcollection:rcsi-recipes",
    "Curated Irish Recipes": "urn:rcollection:rcsi-recipes",
    "MyPlate": "urn:rcollection:myplate",
}


def resolve_collection_source_id(source: str, source_id: str | None = None) -> str | None:
    mapped = SOURCE_COLLECTION_IDS.get(str(source))
    if mapped is not None:
        return mapped
    if source_id is not None and str(source_id).strip():
        return source_id
    source_text = str(source).strip()
    return source_text or None

def count_recipes() -> int:
    rows = run_query(f"MATCH (r:Recipe) WHERE {NEO4J_NOT_DISABLED} RETURN count(r) AS total")
    return int(rows[0]["total"]) if rows else 0


def set_recipe_status(
    recipe_ids: list[str],
    status: str,
    reason: str | None = None,
) -> list[str]:
    """Set `status` on recipes by ID (matches recipe_id or id). Returns the
    resolved canonical recipe_ids that were updated — the caller needs them
    for ES sync and cache invalidation, and their count is the affected count.

    Disabling stamps disabled_at/disabled_reason; enabling clears them.
    """
    ids = list(dict.fromkeys(str(rid).strip() for rid in recipe_ids if str(rid).strip()))
    if not ids:
        return []

    # Equality on the raw property (no toString wrapper) so the planner can use
    # the recipe_id/id indexes — wrapping degrades every batch to label scans.
    query = """
    UNWIND $ids AS rid
    MATCH (r:Recipe)
    WHERE r.recipe_id = rid OR r.id = rid
    SET r.status = $status,
        r.disabled_at = (CASE WHEN $status = $disabled THEN datetime() ELSE null END),
        r.disabled_reason = (CASE WHEN $status = $disabled THEN $reason ELSE null END)
    RETURN coalesce(toString(r.recipe_id), toString(r.id)) AS recipe_id
    """
    updated: list[str] = []
    for start in range(0, len(ids), _STATUS_BATCH_SIZE):
        rows = run_query(query, {
            "ids": ids[start:start + _STATUS_BATCH_SIZE],
            "status": status,
            "disabled": STATUS_DISABLED,
            "reason": reason,
        })
        updated.extend(str(row["recipe_id"]) for row in rows if row.get("recipe_id"))
    return updated


def resolve_recipe_ids_by_query(where_clause: str, params: dict[str, Any]) -> list[str]:
    """Resolve every recipe ID matching a param_search WHERE clause.

    Single pass on purpose: SKIP/LIMIT paging re-runs the full facet match
    (and a sort on a computed value) once per page, and the caller holds the
    complete ID list in memory anyway.
    """
    query = f"""
    MATCH (r:Recipe)
    {where_clause}
    RETURN coalesce(toString(r.recipe_id), toString(r.id)) AS recipe_id
    """
    rows = run_query(query, {k: v for k, v in params.items() if k not in ("limit", "offset")})
    return list(dict.fromkeys(str(row["recipe_id"]) for row in rows if row.get("recipe_id")))


def fetch_recipe_scores_by_ids(ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    query = """
    UNWIND $ids AS rid
    MATCH (r:Recipe)
    WHERE r.recipe_id = rid OR r.id = rid
    RETURN rid AS recipe_id,
           coalesce(r.totalsustainabilityperserving, null) AS sust_score,
           r.duration AS duration,
           r.serves AS serves,
           r.source AS source,
           r.title AS title
    """
    rows = run_query(query, {"ids": ids})
    return {
        str(record.get("recipe_id")): record
        for record in rows
        if record.get("recipe_id") is not None
    }


def fetch_recipe_image_urls_by_ids(ids: list[str]) -> dict[str, str | None]:
    if not ids:
        return {}
    query = """
    UNWIND $ids AS rid
    MATCH (r:Recipe)
    WHERE r.recipe_id = rid OR r.id = rid
    RETURN rid AS recipe_id, r.image_url AS image_url
    """
    rows = run_query(query, {"ids": ids})
    return {
        str(record.get("recipe_id")): record.get("image_url")
        for record in rows
        if record.get("recipe_id") is not None
    }


def fetch_recipe_dish_types_by_ids(ids: list[str]) -> dict[str, list[str]]:
    """Return a mapping of recipe_id -> list of dish-type tag names."""
    if not ids:
        return {}
    query = """
    UNWIND $ids AS rid
    MATCH (r:Recipe)
    WHERE r.recipe_id = rid OR r.id = rid
    OPTIONAL MATCH (r)-[:HAS_TAG]->(dt:Tag)
      WHERE dt.category = 'dish-type'
    WITH rid, [n IN collect(DISTINCT dt.name) WHERE n IS NOT NULL AND trim(toString(n)) <> ""] AS dish_types
    RETURN rid AS recipe_id, dish_types
    """
    rows = run_query(query, {"ids": ids})
    return {
        str(record.get("recipe_id")): list(record.get("dish_types") or [])
        for record in rows
        if record.get("recipe_id") is not None
    }


def fetch_recipe_allergens_by_ids(ids: list[str]) -> dict[str, list[str]]:
    """Return a mapping of recipe_id -> distinct allergen names (via ingredients)."""
    if not ids:
        return {}
    query = """
    UNWIND $ids AS rid
    MATCH (r:Recipe)
    WHERE r.recipe_id = rid OR r.id = rid
    OPTIONAL MATCH (r)-[:HAS_INGREDIENT]->(:Ingredient)-[:HAS_ALLERGEN]->(al:Allergen)
    WITH rid, r, collect(DISTINCT al.name) AS detected
    RETURN rid AS recipe_id, reduce(names = [], name IN detected + coalesce(r.declared_allergens, []) |
      CASE WHEN name IS NULL OR trim(name) = "" OR name IN names THEN names ELSE names + name END
    ) AS allergens
    """
    rows = run_query(query, {"ids": ids})
    return {
        str(record.get("recipe_id")): list(record.get("allergens") or [])
        for record in rows
        if record.get("recipe_id") is not None
    }


def update_recipe_in_neo4j(
    recipe_id: str,
    instructions: list[str] | None = None,
    image_url: str | None = None,
    source_id: str | None = None,
    expert_recipe: bool | None = None,
    title: str | None = None,
    allergens: list[str] | None = None,
    tags: list[str] | None = None,
    duration: float | None = None,
    seasonality: list[str] | None = None,
) -> bool:
    """Patch mutable fields on an existing Recipe node. Returns False if not found."""
    if all(v is None for v in [instructions, image_url, source_id, expert_recipe, title, allergens, tags, duration, seasonality]):
        return True  # nothing to do

    set_clauses = []
    params: dict[str, Any] = {"recipe_id": recipe_id}

    if instructions is not None:
        set_clauses.append("r.instructions = $instructions")
        params["instructions"] = instructions
    if image_url is not None:
        set_clauses.append("r.image_url = $image_url")
        params["image_url"] = image_url
    if source_id is not None:
        set_clauses.append("r.source_id = $source_id")
        params["source_id"] = source_id
    if expert_recipe is not None:
        set_clauses.append("r.expert_recipe = $expert_recipe")
        params["expert_recipe"] = expert_recipe
    if title is not None:
        set_clauses.append("r.title = $title")
        params["title"] = title
    if duration is not None:
        set_clauses.append("r.duration = $duration")
        params["duration"] = duration
    if seasonality is not None:
        set_clauses.append("r.seasonality = $seasonality")
        params["seasonality"] = seasonality
    if allergens is not None:
        set_clauses.append("r.declared_allergens = $declared_allergens")
        set_clauses.append("r.declared_allergens_updated_at = datetime()")
        set_clauses.append("r.declared_allergens_source = 'recipe_edit'")
        params["declared_allergens"] = sorted({name.strip().lower() for name in allergens if name.strip()})
    set_clauses.append("r.edited = true")
    set_clauses.append("r.edited_at = datetime()")

    result = run_query(
        f"MATCH (r:Recipe) WHERE r.recipe_id = $recipe_id OR r.id = $recipe_id SET {', '.join(set_clauses)} RETURN coalesce(r.recipe_id, r.id) AS rid",
        params,
    )
    if not result:
        return False

    if tags is not None:
        with driver.session() as session:
            session.run(
                """
                MATCH (r:Recipe)-[rel:HAS_TAG]->(tag:Tag)
                WHERE r.recipe_id = $recipe_id OR r.id = $recipe_id
                  AND coalesce(tag.category, '') NOT IN [
                    'dietary', 'dietary_option', 'nutrition_claim', 'dish-type'
                  ]
                DELETE rel
                """,
                {"recipe_id": recipe_id},
            )
            for tag in tags:
                session.run(
                    """
                    MATCH (r:Recipe)
                    WHERE r.recipe_id = $recipe_id OR r.id = $recipe_id
                    MERGE (t:Tag {name: $tag})
                    MERGE (r)-[:HAS_TAG]->(t)
                    """,
                    {"recipe_id": recipe_id, "tag": tag},
                )

    return True


def set_recipe_cost(recipe_id: str, pipeline_trace: dict | None) -> None:
    """Store the EU cost facet as the recipe's main cost category."""
    profile = ((pipeline_trace or {}).get("profiling") or {}).get("cost_profile") or {}
    facet = next((f for f in profile.get("cost_facet") or [] if f.get("region") == "EU"), None)
    if not facet:
        return
    with driver.session() as session:
        session.run(
            """MATCH (r:Recipe {recipe_id: $id})
            SET r.cost_category = $category, r.cost_category_code = $code,
                r.cost_category_status = $status, r.cost_price_coverage = $coverage""",
            {"id": recipe_id, "category": facet.get("category"), "code": facet.get("category_code"),
             "status": facet.get("status"), "coverage": facet.get("priced_weight_coverage")},
        )


def upsert_recipe_to_neo4j(
    recipe_id: str,
    title: str,
    ingredient_lines: list[str],
    ingredient_names: list[str],
    measurements: list[str],
    instructions: list[str],
    duration: float,
    serves: float,
    image_url: str | None,
    allergens: list[str],
    user_tags: list[str],
    source: str = "user",
    source_id: str | None = None,
    expert_recipe: bool = False,
    creator: str | None = None,
    url: str | None = None,
    seasonality: list[str] | None = None,
    declared_allergens: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Write (or update) a recipe and its ingredient/allergen/tag graph in Neo4j.

    Args:
        ingredient_lines: Original raw strings ("1 cup flour") — stored on Ingredients_original.
        ingredient_names:  Clean names ("flour") — stored on Ingredient nodes.
        measurements:      Quantity+unit strings ("1 cup") — stored on HAS_INGREDIENT edge.
        allergens:         Legacy caller detection hints, retained in the return set.
                            Ingredient keyword writes use the shared name detector.
        declared_allergens: Recipe-level positive claims, stored separately from
                            inferred ingredient facts. None preserves existing claims;
                            [] clears only recipe-owned claims. Imported metadata is
                            not independently verified source truth.
        user_tags:         Only the tags the user explicitly supplied. Diet tags
                            (nut_free, dairy_free, ...) are derived *here*, from the
                            complete allergen set this function detects (keyword +
                            FoodOn) -- not from the caller's pre-write guess, which
                            cannot see what step 3b finds.
        url:               Original recipe page. ``None`` preserves an existing
                            URL so imports without one cannot erase provenance.

    Returns:
        (full_allergens, final_tags) -- the complete post-detection allergen set and
        the tags actually written, for the caller to keep its own state consistent
        (e.g. the legacy Elasticsearch writer) instead of reusing its stale guess.
    """
    source_id = resolve_collection_source_id(source, source_id)

    with driver.session() as session:
        # 1. Upsert the Recipe node
        session.run(
            """
            MERGE (r:Recipe {recipe_id: $recipe_id})
            SET r.title         = $title,
                r.source        = $source,
                r.source_id     = $source_id,
                r.expert_recipe = $expert_recipe,
                r.status        = 'active',
                r.duration      = $duration,
                r.serves        = $serves,
                r.image_url     = $image_url,
                r.url           = coalesce($url, r.url),
                r.instructions  = $instructions,
                r.seasonality   = coalesce($seasonality, r.seasonality),
                r.edited        = coalesce(r.edited, false),
                // The Keycloak subject of whoever created this, set once and
                // never overwritten: a later edit by someone else must not
                // rewrite authorship. Redacted from public responses.
                r.creator       = coalesce(r.creator, $creator)
            FOREACH (_ IN CASE WHEN $declared_allergens IS NULL THEN [] ELSE [1] END |
                SET r.declared_allergens = $declared_allergens,
                    r.declared_allergens_source = $declaration_source,
                    r.declared_allergens_updated_at = datetime()
            )
            """,
            {
                "recipe_id": recipe_id,
                "title": title,
                "source": source,
                "source_id": source_id,
                "expert_recipe": expert_recipe,
                "duration": duration,
                "serves": serves,
                "image_url": image_url,
                "url": url,
                "instructions": instructions,
                "seasonality": seasonality,
                "creator": creator,
                "declared_allergens": (
                    sorted({name.strip().lower() for name in declared_allergens if name.strip()})
                    if declared_allergens is not None else None
                ),
                "declaration_source": "recipe_create" if source == "user" else "imported_recipe_metadata",
            },
        )

        # 2. Replace the recipe-owned ingredient projection. MERGE alone is not
        # sufficient for edits: removed ingredients would otherwise remain linked,
        # and position-based Ingredients_original nodes could retain stale MAPS_TO
        # relationships when their text changes.
        session.run(
            """
            MATCH (r:Recipe {recipe_id: $recipe_id})
            OPTIONAL MATCH (r)-[rel:HAS_INGREDIENT|HAS_INGREDIENT_ORIGINAL]->()
            DELETE rel
            """,
            {"recipe_id": recipe_id},
        )
        session.run(
            """
            MATCH (o:Ingredients_original)
            WHERE o.original_id STARTS WITH $original_prefix
              AND NOT EXISTS {
                  MATCH (:Recipe)-[:HAS_INGREDIENT_ORIGINAL]->(o)
              }
            DETACH DELETE o
            """,
            {"original_prefix": f"{recipe_id}:"},
        )

        # 2a. Upsert each ingredient
        for position, (line, name, measurement) in enumerate(
            zip(ingredient_lines, ingredient_names, measurements)
        ):
            non_food = is_unambiguous_non_food_ingredient(name)
            session.run(
                """
                MATCH (r:Recipe {recipe_id: $recipe_id})

                MERGE (o:Ingredients_original {original_id: $original_id})
                SET o.name         = $line,
                    o.original_text = $line,
                    o.source       = $source,
                    o.status       = 'active'
                MERGE (r)-[:HAS_INGREDIENT_ORIGINAL {position: $position}]->(o)

                MERGE (i:Ingredient {name: $name})
                ON CREATE SET
                    i.canonical_id = randomUUID(),
                    i.source       = $source,
                    i.status       = 'resolved',
                    i.non_food     = $non_food
                ON MATCH SET
                    i.canonical_id = coalesce(i.canonical_id, randomUUID()),
                    i.source       = coalesce(i.source, $source),
                    i.status       = coalesce(i.status, 'resolved'),
                    i.non_food     = coalesce(i.non_food, false) OR $non_food

                MERGE (o)-[:MAPS_TO]->(i)
                FOREACH (_ IN CASE WHEN $non_food THEN [] ELSE [1] END |
                    MERGE (r)-[hi:HAS_INGREDIENT]->(i)
                    SET hi.measurement = $measurement,
                        hi.position = $position,
                        hi.unit = null
                )
                """,
                {
                    "recipe_id": recipe_id,
                    "original_id": f"{recipe_id}:{position}",
                    "position": position,
                    "line": line,
                    "name": name,
                    "measurement": measurement,
                    "source": source,
                    "non_food": non_food,
                },
            )

        # 2b. Link any brand-new ingredient (no HAS_CLASS yet) to FoodOn,
        # same 4-tier cascade as the batch corpus rebuild
        # (scripts/facets/link_foodon_classes.py) via the shared
        # foodon_matching module -- so step 3b's FoodOn-ancestry allergen
        # match and downstream vegan/vegetarian classification can see this
        # recipe's ingredients immediately, not just after the next manual
        # batch relink. Only touches ingredients missing a link; never
        # re-evaluates ones the batch pipeline (or a prior import) already
        # classified.
        unclassified = session.run(
            """
            MATCH (r:Recipe {recipe_id: $recipe_id})-[:HAS_INGREDIENT]->(i:Ingredient)
            WHERE coalesce(i.non_food, false) = false
              AND NOT EXISTS { MATCH (i)-[:HAS_CLASS]->(:FoodOnClass) }
            RETURN DISTINCT i.canonical_id AS ingredient_id, i.name AS name
            """,
            {"recipe_id": recipe_id},
        )
        unclassified_ingredients = [dict(r) for r in unclassified]
        if unclassified_ingredients:
            label_index = _get_foodon_label_index(session)
            for ing in unclassified_ingredients:
                hit = match_ingredient_to_foodon(ing["name"], label_index)
                if not hit:
                    continue
                foodon_id, method, confidence, approximate = keep_food_groups(session, ing["name"], hit)
                write_foodon_link(
                    session, ing["ingredient_id"], foodon_id,
                    method=method, confidence=confidence, approximate=approximate,
                    ancestor_level=(method == "ancestor_embedding"),
                )

        # Recipe claims never seed shared ingredient facts; use contextual name evidence.
        for allergen in _ALLERGEN_KEYWORDS:
            ingredient_hits = [
                {"name": name, "hits": result[0], "presence": result[1]}
                for name in sorted(set(ingredient_names))
                if (result := _allergen_keyword_evidence(name, allergen))[0]
            ]
            if not ingredient_hits:
                continue
            session.run(
                """
                UNWIND $ingredient_hits AS candidate
                MATCH (r:Recipe {recipe_id: $recipe_id})-[:HAS_INGREDIENT]->(i:Ingredient {name: candidate.name})
                WITH i, candidate
                MERGE (al:Allergen {name: $allergen})
                SET al.canonical_id = $allergen,
                    al.eu_label = $eu_label,
                    al.jurisdiction = "EU",
                    al.fato_class_iri = $fato_class_iri,
                    al.foodon_label_claim_id = $foodon_label_claim_id,
                    al.classification_version = $classification_version
                FOREACH (_ IN CASE candidate.presence WHEN 'contains' THEN [1] ELSE [] END |
                MERGE (i)-[rel:HAS_ALLERGEN]->(al)
                SET rel.sources = CASE
                        WHEN rel.sources IS NULL THEN ["keyword"]
                        WHEN "keyword" IN rel.sources THEN rel.sources
                        ELSE rel.sources + ["keyword"]
                    END,
                    rel.keyword_matches = CASE
                        WHEN rel.keyword_matches IS NULL THEN candidate.hits
                        ELSE rel.keyword_matches
                             + [x IN candidate.hits
                                WHERE NOT x IN rel.keyword_matches]
                    END,
                    rel.presence = "contains",
                    rel.evidence_status = "inferred",
                    rel.classification_version = $classification_version
                )
                WITH i, al, candidate
                SET i.canonical_id = coalesce(i.canonical_id, randomUUID())
                MERGE (declaration:AllergenDeclaration {
                    declaration_id:
                        "ingredient:" + toString(i.canonical_id)
                        + ":allergen:" + al.name
                        + ":version:" + $classification_version
                })
                ON CREATE SET declaration.created_at = datetime()
                SET declaration.declaration_type =
                        "inferred_ingredient_presence",
                    declaration.presence = CASE WHEN declaration.presence = 'contains'
                                               THEN 'contains' ELSE candidate.presence END,
                    declaration.evidence_status = 'inferred',
                    declaration.sources = coalesce(declaration.sources, [])
                        + CASE WHEN 'keyword' IN coalesce(declaration.sources, []) THEN [] ELSE ['keyword'] END,
                    declaration.keyword_matches = candidate.hits,
                    declaration.fato_class_iri =
                        $fato_declaration_class_iri,
                    declaration.classification_version =
                        $classification_version,
                    declaration.updated_at = datetime()
                MERGE (i)-[:HAS_DECLARATION]->(declaration)
                MERGE (declaration)-[:CONCERNS]->(al)
                """,
                {
                    "recipe_id": recipe_id,
                    "allergen": allergen,
                    "ingredient_hits": ingredient_hits,
                    **_allergen_ontology_params(allergen),
                },
            )

        # 3b. FoodOn-ancestry allergen matching -- catches allergens the
        # keyword scan above misses. An ingredient's FoodOn class can mark it
        # as a tree nut or fish product even when its name uses none of the
        # keywords on the list (e.g. an exotic name, or a branded product).
        # Mirrors scripts/neo4j/tag_allergens.py's _tag_by_foodon exactly
        # (same shared ALLERGEN_DETECTION_RULES / exclusion regexes), scoped
        # to just this recipe's already-shared Ingredient nodes. Only affects
        # ingredients that already have a HAS_CLASS link from the bulk
        # FoodOn-classification pipeline -- a genuinely brand-new ingredient
        # name has none yet, same limitation food_groups derivation already
        # documents.
        supported_links = [item for batch in ingredient_link_batches(session, recipe_id=recipe_id)
                           for item in batch]
        for allergen_name, rule in ALLERGEN_DETECTION_RULES.items():
            if not rule["roots"]:
                continue
            session.run(
                """
                MATCH (r:Recipe {recipe_id: $recipe_id})-[:HAS_INGREDIENT]->(i:Ingredient)
                             -[:HAS_CLASS]->(f:FoodOnClass)
                MATCH (f)-[:SUBCLASS_OF*0..]->(a:FoodOnClass)
                WHERE a.foodon_id IN $roots
                  AND any(item IN $supported_links WHERE item.element_id = elementId(i)
                          AND item.name = i.name AND f.foodon_id IN item.class_ids)
                  AND none(pattern IN $name_exclusions
                           WHERE toLower(i.name) =~ pattern)
                WITH i, collect(DISTINCT a.foodon_id) AS foodon_ids,
                     collect(DISTINCT a.label) AS foodon_labels
                MERGE (al:Allergen {name: $allergen})
                SET al.canonical_id = $allergen,
                    al.eu_label = $eu_label,
                    al.jurisdiction = "EU",
                    al.fato_class_iri = $fato_class_iri,
                    al.foodon_label_claim_id = $foodon_label_claim_id,
                    al.classification_version = $classification_version
                MERGE (i)-[rel:HAS_ALLERGEN]->(al)
                SET rel.sources = CASE
                        WHEN rel.sources IS NULL THEN ["foodon"]
                        WHEN "foodon" IN rel.sources THEN rel.sources
                        ELSE rel.sources + ["foodon"]
                    END,
                    rel.foodon_ids = foodon_ids,
                    rel.foodon_labels = foodon_labels,
                    rel.presence = "contains",
                    rel.evidence_status = "inferred",
                    rel.classification_version = $classification_version
                WITH i, al, rel
                SET i.canonical_id = coalesce(i.canonical_id, randomUUID())
                MERGE (declaration:AllergenDeclaration {
                    declaration_id:
                        "ingredient:" + toString(i.canonical_id)
                        + ":allergen:" + al.name
                        + ":version:" + $classification_version
                })
                ON CREATE SET declaration.created_at = datetime()
                SET declaration.declaration_type =
                        "inferred_ingredient_presence",
                    declaration.presence = rel.presence,
                    declaration.evidence_status = rel.evidence_status,
                    declaration.sources = rel.sources,
                    declaration.foodon_ids = rel.foodon_ids,
                    declaration.foodon_labels = rel.foodon_labels,
                    declaration.keyword_matches =
                        coalesce(rel.keyword_matches, []),
                    declaration.fato_class_iri =
                        $fato_declaration_class_iri,
                    declaration.classification_version =
                        $classification_version,
                    declaration.updated_at = datetime()
                MERGE (i)-[:HAS_DECLARATION]->(declaration)
                MERGE (declaration)-[:CONCERNS]->(al)
                """,
                {
                    "recipe_id": recipe_id,
                    "allergen": allergen_name,
                    "roots": rule["roots"],
                    "supported_links": supported_links,
                    "name_exclusions": ALLERGEN_EXCLUSION_REGEXES.get(
                        allergen_name, []
                    ),
                    **_allergen_ontology_params(allergen_name),
                },
            )

        # Read back the complete allergen set detected above (keyword + FoodOn
        # + whatever the caller already knew) before deriving anything from
        # it. Computing diet tags / suitability from the caller's pre-write
        # guess instead of this would silently ignore whatever step 3b just
        # found -- exactly the ordering bug this read-back exists to close.
        full_allergens = sorted(
            set(
                session.run(
                    """
                    MATCH (r:Recipe {recipe_id: $recipe_id})
                    OPTIONAL MATCH (r)-[:HAS_INGREDIENT]->(:Ingredient)-[:HAS_ALLERGEN]->(al:Allergen)
                    WITH r, collect(DISTINCT al.name) AS detected
                    RETURN detected + coalesce(r.declared_allergens, []) AS names
                    """,
                    {"recipe_id": recipe_id},
                ).single()["names"]
            )
            | set(allergens)
        )

        # 4. Add diet tags on the Recipe node -- derived from full_allergens,
        # not the caller's pre-detection guess, merged with whatever tags the
        # user explicitly supplied. Rules come from utils.diet_tags, the same
        # single source scripts/facets/tag_diet.py reads for the batch corpus.
        final_tags = sorted(set(compute_diet_tags(set(full_allergens))) | set(user_tags))
        for tag in final_tags:
            session.run(
                """
                MATCH (r:Recipe {recipe_id: $recipe_id})
                MERGE (t:Tag {name: $tag})
                ON CREATE SET t.category = 'dietary'
                MERGE (r)-[:HAS_TAG]->(t)
                """,
                {"recipe_id": recipe_id, "tag": tag},
            )

        # 5. Vegan/vegetarian suitability (keyword-only, mirrors
        # scripts/neo4j/classify_vegan_vegetarian.py's rules but scoped to
        # this one recipe at creation time, before that FoodOn-root-based
        # batch job ever sees it). Conservative on purpose: without a FoodOn
        # class link for brand-new ingredient names, blocking evidence is
        # trustworthy but the absence of it is not, so this only ever writes
        # "not_suitable" or "unknown" -- never "suitable" -- matching the
        # restraint the batch classifier itself uses for its own keyword path.
        allergen_set = set(full_allergens)
        keyword_evidence = detect_allergen_evidence_from_names(ingredient_names)
        for group in SUPPORTED_CONSUMER_GROUPS:
            status, blocking = _classify_recipe_suitability(
                title, ingredient_names, allergen_set, group, evidence=keyword_evidence
            )
            session.run(
                """
                MATCH (r:Recipe {recipe_id: $recipe_id})
                MERGE (g:ConsumerGroup {name: $group})
                MERGE (r)-[rel:SUITABILITY_FOR]->(g)
                SET rel.status = $status,
                    rel.scope = "recipe_composition",
                    rel.blocking_ingredients = $blocking,
                    rel.reason_codes = CASE $status
                      WHEN "not_suitable" THEN ["blocking_ingredient"]
                      ELSE ["incomplete_ingredient_evidence"] END,
                    rel.sources = ["keyword"],
                    rel.classification_version = $version,
                    rel.updated_at = datetime()
                """,
                {
                    "recipe_id": recipe_id,
                    "group": group,
                    "status": status,
                    "blocking": blocking,
                    "version": classification_version(group),
                },
            )

    # Mark only after the existing import/allergen workflow has completed.
    with driver.session() as session:
        session.run('''MATCH (r:Recipe {recipe_id:$id})
            SET r.matching_input_revision=randomUUID()''', {'id':recipe_id}).consume()
    return full_allergens, final_tags


# One shared rule source drives API analysis, per-recipe graph writes, and the
# corpus-wide tagger. Keeping a second hand-copied map here previously let the
# API silently miss keywords added to the batch path.
_ALLERGEN_KEYWORDS: dict[str, list[str]] = {
    allergen: list(dict.fromkeys(rule["keywords"] + ALLERGEN_POSSIBLE_KEYWORDS.get(allergen, [])))
    for allergen, rule in ALLERGEN_DETECTION_RULES.items()
}


def _allergen_ontology_params(allergen: str) -> dict[str, str | None]:
    mapping = ALLERGEN_ONTOLOGY_MAPPINGS.get(allergen)
    return {
        "eu_label": mapping.eu_label if mapping else allergen,
        "foodon_label_claim_id": (
            mapping.foodon_label_claim_id if mapping else None
        ),
        "fato_class_iri": FATO_ALLERGEN_CLASS_IRI,
        "fato_declaration_class_iri": (
            FATO_ALLERGEN_DECLARATION_CLASS_IRI
        ),
        "classification_version": CLASSIFICATION_VERSION,
    }


def _allergen_keyword_regex(keyword: str) -> str:
    return rf".*{keyword_pattern(keyword)}.*"


_LEGACY_NON_DAIRY_NAMES = (
    r"^(?:powdered butter|cream rice|cream parsley|milk rice|"
    r"coconut paste milk|butter almond|oil cocoa butter|butter paper)$",
    r"^cream sherry$",
)

_GLUTEN_SAFE_PATTERNS = (
    r"\bgluten[\s-]*free\b",
    r"^gluten[\s-]+(?:baking flour|self raising flour|flour|soy sauce|bread|"
    r"pasta|flour almond coconut|flour mix|bread mix)$",
    r"\bbuckwheat\b",
    r"\b(?:rice|tapioca|potato|almond|coconut|besan|chickpea|garbanzo|corn|maize|"
    r"quinoa|cassava|arrowroot|pumpkin[\s-]+seed)[\s-]+(?:garbanzo[\s-]+|starch[\s/]+)?flour\b",
    r"\b(?:rice|pulse|chickpea|corn|maize|quinoa)[\s-]+"
    r"(?:noodles?|pasta|spaghetti)\b",
    r"\b(?:edamame|mung[\s-]+bean)[\s-]+fettuccine\b",
    r"\b(?:rice|mung[\s-]+bean)[\s-]+vermicelli(?:[\s-]+noodles?)?\b",
    r"\btamari\b",
    r"^(?:ground|minced|fresh|crystallized|crystallised|pickled|glace)?"
    r"[\s-]*ginger$",
    r"\b(?:wine|vinegar|vinaigrette)\b",
)


def _is_gluten_safe_name(name: str) -> bool:
    normalized = re.sub(r"\s+", " ", name.strip().casefold())
    return any(re.search(pattern, normalized) for pattern in _GLUTEN_SAFE_PATTERNS)


@lru_cache(maxsize=1024)
def _allergen_keyword_patterns(keyword: str) -> tuple[re.Pattern, re.Pattern, re.Pattern]:
    """Keep fixed keyword patterns out of Python's shared, limited regex cache."""
    pattern = keyword_pattern(keyword)
    return (
        re.compile(pattern),
        re.compile(r"\b(?:without|no(?:[\s-]+added)?|(?:does|do|did)\s*n[o']?t\s+contain|"
                   r"doesn['’]t\s+contain|(?:free|clear)\s+(?:of|from))\s+(?:any\s+)?" + pattern),
        re.compile(pattern + r"[ -]*free\b"),
    )


def _keyword_matches(name: str, keyword: str) -> bool:
    """Match an allergen keyword as words, not as an arbitrary substring."""
    return _allergen_keyword_patterns(keyword)[0].search(name.casefold()) is not None


_SUITABILITY_NAME_EXCLUSIONS: dict[str, list[str]] = {
    "vegan": VEGAN_NAME_EXCLUSIONS,
    "vegetarian": VEGETARIAN_NAME_EXCLUSIONS,
    "pescatarian": PESCATARIAN_NAME_EXCLUSIONS,
}


def _classify_recipe_suitability(
    title: str, ingredient_names: list[str], allergens: set[str], group: str,
    evidence: list[dict[str, Any]] | None = None,
) -> tuple[str, list[str]]:
    """Keyword-only vegan/vegetarian check for one recipe's title + ingredients.

    Uses the same GROUP_RULES keyword lists and name exclusions as
    scripts/neo4j/classify_vegan_vegetarian.py so a later corpus-wide rerun
    of that script is consistent with, not contradicting, this result.

    Checks the title too, not just ingredient names: a recipe named "Bacon
    and sweetcorn baked potato" must block vegan/vegetarian even when its
    actual ingredient ("rashers") has no FoodOn class link and matches no
    keyword -- the dish name itself is real evidence the ingredient-only
    scan can miss entirely.
    """
    rule = GROUP_RULES[group]
    def _blocked(name: str) -> bool:
        hits, presence = dietary_keyword_evidence(name, group)
        return bool(hits) and presence == "contains"

    blocking_names = sorted({name for name in ingredient_names if _blocked(name)})
    title_hits, title_presence = dietary_title_evidence(title or '', group)
    title_blocked = bool(title_hits) and title_presence == 'contains'
    gating = diet_gating_allergens(set(allergens), evidence) if evidence is not None else set(allergens)
    if blocking_names or title_blocked or (gating & set(rule["blocking_allergens"])):
        return "not_suitable", blocking_names
    return "unknown", []


def find_ingredient_substitutes(ingredient_name: str) -> dict[str, Any]:
    """Return substitution candidates for an ingredient.

    Lookup order:
      1. HAS_SUBSTITUTION edges (MISKG-curated, most reliable).
      2. FoodOn taxonomy siblings (3-hop ancestor, broader coverage).

    Returns a dict with keys:
      - ``candidates``: ordered list of substitute ingredient names (may be empty)
      - ``source``: "graph_direct" | "foodon_taxonomy" | None
    """
    # --- Priority 1a: MISKG HAS_SUBSTITUTION — exact name match ---
    direct_query = """
    MATCH (i:Ingredient)
    WHERE toLower(i.name) = toLower($name)
    MATCH (i)-[:HAS_SUBSTITUTION]->(sub:Ingredient)
    RETURN sub.name AS name
    LIMIT 10
    """
    rows = run_query(direct_query, {"name": ingredient_name})
    candidates = [r["name"] for r in rows if r.get("name")]
    if candidates:
        return {"candidates": candidates, "source": "graph_direct"}

    # --- Priority 1b: MISKG HAS_SUBSTITUTION — single-word-qualifier variant match ---
    # Catches true modifiers: "salted butter", "unsalted butter", "clarified butter".
    # Rejects compound ingredients like "unsweetened apple butter" or "creamy peanut butter"
    # by requiring the variant name to be exactly two words (one qualifier + the ingredient).
    variant_query = """
    MATCH (i:Ingredient)
    WHERE toLower(i.name) ENDS WITH (' ' + toLower($name))
      AND size(split(i.name, ' ')) = 2
    MATCH (i)-[:HAS_SUBSTITUTION]->(sub:Ingredient)
    WHERE toLower(sub.name) <> toLower($name)
    RETURN sub.name AS name, count(*) AS freq
    ORDER BY freq DESC
    LIMIT 10
    """
    rows = run_query(variant_query, {"name": ingredient_name})
    candidates = [r["name"] for r in rows if r.get("name")]
    if candidates:
        return {"candidates": candidates, "source": "graph_direct"}

    # --- Priority 2: FoodOn taxonomy — tightest fit first ---
    # Try 1 hop up, then 2, then 3. Stop at the first depth that yields
    # results so substitutes stay as close in the taxonomy as possible.
    taxonomy_query_tmpl = """
    MATCH (i:Ingredient)
    WHERE toLower(i.name) = toLower($name)
    MATCH (i)-[:HAS_CLASS]->(c:FoodOnClass)
    MATCH (c)-[:SUBCLASS_OF*{depth}]->(ancestor:FoodOnClass)
    MATCH (sib:FoodOnClass)-[:SUBCLASS_OF*1..{depth}]->(ancestor)
    WHERE sib <> c
    MATCH (cand:Ingredient)-[:HAS_CLASS]->(sib)
    WHERE toLower(cand.name) <> toLower($name)
    RETURN DISTINCT cand.name AS name
    LIMIT 10
    """
    for depth in [1, 2, 3]:
        query = taxonomy_query_tmpl.replace("{depth}", str(depth))
        rows = run_query(query, {"name": ingredient_name})
        candidates = [r["name"] for r in rows if r.get("name")]
        if candidates:
            return {"candidates": candidates, "source": "foodon_taxonomy"}

    return {"candidates": [], "source": None}


_VEGETABLE_NOODLES = re.compile(
    r"\b(?:courgettes?|zucchinis?|squash|carrots?|cucumbers?|sweet[ -]potato(?:es)?|"
    r"kelp|konjac|shirataki|vegetable|veggie|vege)[a-z ,]*?\bnoodles?\b"
    r"|\bspiral(?:i[sz]ed|ised)\b[^;]*?\bnoodles?\b"
    r"|\bnoodles?\b(?=[^;]*\bspiral(?:i[sz]ed|ised)\b)"
)
# Not grape wine, so no sulphite declaration can be assumed from the word "wine".
_WINE_NOT_SULPHITE = re.compile(
    r"\b(?:\w+[ -])?wine[ -]+vinegar\b|\b(?:rice|plum|ginger)[ -]+wine\b|\bwine[ -]+gums?\b"
    r"|\bvinegar\b[^;]{0,12}?[(,][^)]*\bwine\b[^)]*\)?"
    r"|\b(?:champagne|vermouth)[ -]+vinegar\b"
)
_EXAMPLE_TAIL = re.compile(
    r"\s*[\(,;]?\s*\b(?:such as|e\.g\.?|eg\.?|for (?:example|instance)|try|(?:of )?your choice)\b.*$", re.IGNORECASE
)


def _allergen_lexical_hits(name: str, allergen: str) -> list[str]:
    """Keep an alternative in one clause from masking another clause's food."""
    normalized = name.strip().casefold()
    # Commas and ampersands occur inside food names and free-from qualifiers.
    clauses = re.split(r"\s+(?:and|with|plus|or)\s+|[;+]", normalized)
    hits: set[str] = set()
    for clause in clauses:
        if allergen == "egg" and re.search(r"\begg[ -]*free\b", clause):
            continue
        if allergen == "egg" and re.search(r"\bmayo(?:nnaise)?\b", clause) and re.search(
            r"\b(?:vegan|eggless|egg[ -]*less|plant[ -]*based|dairy[ -]*free)\b", clause
        ):
            continue
        if allergen == "fish" and re.search(
            r"\b(?:vegan|vegetarian|fish[ -]*free|anchovy[ -]*free)\b[^;]*\bworcester", clause
        ):
            continue
        if allergen == "milk" and any(re.fullmatch(p, clause.strip()) for p in _LEGACY_NON_DAIRY_NAMES):
            continue
        if allergen == "gluten" and _is_gluten_safe_name(clause):
            continue
        keywords = _ALLERGEN_KEYWORDS[allergen]
        if allergen == "wheat" and _is_gluten_safe_name(clause):
            # Gluten-free wheat starch can still contain wheat allergenic proteins.
            keywords = ["wheat", "spelt", "durum", "semolina", "bulgur", "seitan"]
            clause = re.sub(r"\bwheat\s*(?:&\s*gluten\s*)?[ -]*free\b", " ", clause)
        if allergen in {"tree_nut", "peanut"}:
            clause = re.sub(r"\b(?:pine[\s-]*nuts?|chestnuts?|ginger[\s-]*nuts?|soya?[\s-]*nuts?)\b", " ", clause)
        if allergen == "peanut":
            clause = re.sub(r"\b(?:cashew|almond|hazel|brazil|macadamia|pecan|pistachio)[\s-]+nuts?\b", " ", clause)
        if allergen == "sulphites" and re.search(
            r"\b(?:sulphites?|sulfites?)[ -]*free\b", clause
        ):
            continue
        if allergen in {"molluscs", "crustacean_shellfish"}:
            clause = re.sub(r"\boyster[\s-]+mushrooms?\b", "mushroom", clause)
        for keyword in keywords:
            candidate = clause
            # Only adjacent ingredient exclusions; never infer recipe-wide absence.
            if not re.search(r"\bnot\b.*\bwithout\b", candidate):
                _, negated, free_from = _allergen_keyword_patterns(keyword)
                candidate = negated.sub(" ", candidate)
                candidate = free_from.sub(" ", candidate)
            if _keyword_matches(candidate, keyword):
                hits.add(keyword.casefold())
    return sorted(hits)


def _allergen_keyword_evidence(name: str, allergen: str) -> tuple[list[str], str]:
    """Separate a named ingredient from optional choices and product-formulation risks."""
    original_name = name
    if allergen == 'milk':
        name = mask_food_lookalikes(name, 'milk')
        name = mask_diet_alternatives(name, 'vegan')
    elif allergen in {'molluscs', 'crustacean_shellfish'}:
        name = mask_food_lookalikes(name, 'seafood')
    elif allergen == 'fish':
        name = mask_food_lookalikes(name, 'fish')
    elif allergen in {'gluten', 'wheat'}:
        name = re.sub(r'\bwaffle[ -]+(?:(?:iron|maker)s?|cut)\b', ' equipment_or_cut ', name.casefold())
        name = _VEGETABLE_NOODLES.sub(' vegetable_strands ', name.casefold())
    elif allergen == 'sulphites':
        name = re.sub(r'\bchampagne[ -]+(?:grapes?|mango(?:es)?)\b', ' fruit ', name.casefold())
    possible = set(ALLERGEN_POSSIBLE_KEYWORDS.get(allergen, []))
    hits, presence = contextual_hits(
        name, lambda clause: _allergen_lexical_hits(clause, allergen), possible
    )
    if not hits and allergen == 'crustacean_shellfish':
        # Generic imitation crab needs a composition warning, not confirmed crab.
        hits, _ = contextual_hits(
            mask_food_lookalikes(original_name, 'crustacean_formulation'),
            lambda clause: _allergen_lexical_hits(clause, allergen), possible,
        )
        presence = 'possible'
    # Foods named only in an example list ("vegetables such as celery") are not definite.
    if presence == "contains" and _EXAMPLE_TAIL.search(name):
        head = _EXAMPLE_TAIL.sub("", name)
        head_hits, _ = contextual_hits(
            head, lambda clause: _allergen_lexical_hits(clause, allergen), possible
        )
        if not head_hits:
            presence = "possible"
    if allergen == "wheat" and "wheat" not in hits and re.search(
        r"\b(?:rye|oat[ -]+pastry)\b", original_name.casefold()
    ):
        presence = "possible"
    if allergen == "sulphites" and presence == "contains" and re.search(
        r"\b(?:no|without)[ -]+(?:added[ -]+)?sul(?:ph|f)ites?\b|\bsul(?:ph|f)ite[ -]*free\b", original_name.casefold()
    ):
        presence = "possible"  # wine keeps natural sulphites even when none are added
    if allergen == "sulphites" and presence == "contains":
        grape_hits, grape_presence = contextual_hits(
            _WINE_NOT_SULPHITE.sub(" ", name.casefold()),
            lambda clause: _allergen_lexical_hits(clause, allergen), possible,
        )
        if not (grape_hits and grape_presence == "contains"):
            presence = "possible"
    return hits, presence


def _allergen_keyword_hits(name: str, allergen: str) -> list[str]:
    """Compatibility helper for reconciliation of confirmed positive evidence."""
    hits, presence = _allergen_keyword_evidence(name, allergen)
    return hits if presence == "contains" else []


def detect_allergens_from_names(ingredient_names: list[str]) -> list[str]:
    """Return keyword presence labels without whole-name alternative masking."""
    return sorted({
        allergen
        for name in ingredient_names
        for allergen in _ALLERGEN_KEYWORDS
        if (result := _allergen_keyword_evidence(name, allergen))[0] and result[1] == "contains"
    })


def detect_allergen_evidence_from_names(
    ingredient_names: list[str],
) -> list[dict[str, Any]]:
    """Explain keyword allergen detection for an unpersisted recipe.

    Analysis has no graph declaration IDs or FoodOn links yet, so those fields
    are intentionally empty. The shape otherwise matches projected recipe
    evidence and preserves the allergen/ingredient pairing clients need.
    """
    evidence: list[dict[str, Any]] = []
    for raw_name in ingredient_names:
        ingredient = str(raw_name or "").strip()
        if not ingredient:
            continue
        for allergen in _ALLERGEN_KEYWORDS:
            hits, presence = _allergen_keyword_evidence(ingredient, allergen)
            if not hits:
                continue
            evidence.append(
                {
                    "allergen": allergen,
                    "ingredient": ingredient,
                    "ingredient_id": "",
                    "declaration_id": "",
                    "presence": presence,
                    "evidence_status": "inferred",
                    "sources": ["keyword"],
                    "foodon_ids": [],
                    "keyword_matches": hits,
                    "classification_version": CLASSIFICATION_VERSION,
                }
            )
    return sorted(
        evidence,
        key=lambda row: (row["allergen"], row["ingredient"].casefold()),
    )

def infer_diet_tags(allergens: set[str]) -> list[str]:
    """Derive diet tags deterministically from the allergen set.

    Thin wrapper over utils.diet_tags.compute_diet_tags, the single source
    of truth shared with scripts/facets/tag_diet.py -- kept here so existing
    callers don't need to change their import path.
    """
    return compute_diet_tags(allergens)


def _normalize_foodchat_terms(items: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for item in items:
        term = str(item or "").strip().casefold()
        if not term:
            continue
        variants = [term]
        if term.endswith("ies") and len(term) > 3:
            variants.append(term[:-3] + "y")
        elif term.endswith("s") and len(term) > 1 and not term.endswith("ss"):
            variants.append(term[:-1])
        for variant in variants:
            if variant and variant not in seen:
                seen.add(variant)
                normalized.append(variant)
    return normalized


def _normalize_foodchat_tags(items: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for item in items:
        term = str(item or "").strip().casefold()
        if not term:
            continue
        spaced = term.replace("_", " ").replace("-", " ")
        variants = [
            term,
            spaced,
            spaced.replace(" ", "_"),
            spaced.replace(" ", "-"),
        ]
        for variant in variants:
            cleaned = variant.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                normalized.append(cleaned)
    return normalized


_SLOT_TO_DB_TAG: dict[str, str] = {
    "breakfast": "breakfast",
    "lunch": "main-dish",
    "dinner": "main-dish",
    "main-dish": "main-dish",
    "snack": "snacks",
    "snacks": "snacks",
    "dessert": "desserts",
    "desserts": "desserts",
    "beverage": "beverages",
    "beverages": "beverages",
}


_ES_POOL_MULTIPLIER = 10  # how many ES IDs to sample per quota unit before Neo4j filtering

# Sources considered high-quality — boosted in ES random sampling.
_TRUSTED_SOURCES = {"foodhero", "healthyfoods", "irish_safefood"}


def _es_sample_ids(exclude_ids: list[str], pool_size: int) -> list[str]:
    """Sample a random pool of candidate IDs from ES across all recipes.

    No dish-type filter here — ES tags only carry diet labels, not dish types.
    Neo4j handles dish-type filtering against the sampled pool.
    """
    from recipe_wrangler.api.config import get_settings
    from recipe_wrangler.utils.http_pool import get_http_session
    settings = get_settings()

    bool_query: dict = {"must": [{"match_all": {}}]}
    if exclude_ids:
        bool_query["must_not"] = [{"ids": {"values": exclude_ids}}]

    query: dict = {
        "function_score": {
            "query": {"bool": bool_query},
            "random_score": {},
            "boost_mode": "replace",
        }
    }

    payload = {"size": pool_size, "_source": ["id"], "query": query}
    url = f"{settings.elastic_url}/{settings.elastic_index}/_search"
    resp = get_http_session().post(url, json=payload, timeout=settings.elastic_timeout)
    resp.raise_for_status()
    hits = resp.json().get("hits", {}).get("hits", [])
    return [str(h.get("_source", {}).get("id") or h.get("_id") or "").strip() for h in hits if h]


def fetch_foodchat_candidates(request_data: Any) -> dict[str, list[dict]]:
    """Fetch recipe candidates for FoodChat.

    Neo4j scans by dish-type tag directly — ES has no dish-type tags so cannot
    pre-filter. Expensive steps (allergen taxonomy, diet-tag validation) are
    skipped when the caller passes no constraints. Postgres does a single batch
    nutrition fetch across all slots.
    """
    import time
    from recipe_wrangler.repositories.postgres_nutrition import get_recipe_nutrition_batch

    results: dict[str, list[dict]] = {}

    # The CONTAINS filter below matches ingredient and FoodOn-ancestor *names*,
    # so a canonical identifier like `tree_nut` or `crustacean_shellfish` has
    # to become the words that name it (almond, prawn ...) before it can
    # exclude anything. Unknown names pass through as themselves.
    allergies = _normalize_foodchat_terms(
        allergen_name_terms(request_data.user_profile.allergies)
    )
    allergen_labels = allergen_filter_values(request_data.user_profile.allergies)
    exclude_ingredients = _normalize_foodchat_terms(request_data.constraints.exclude_ingredients)
    combined_exclusions = list(dict.fromkeys(allergies + exclude_ingredients))
    include_ingredients = _normalize_foodchat_terms(request_data.constraints.include_ingredients)
    exclude_ids: list[str] = [
        str(rid).strip() for rid in request_data.constraints.exclude_recipe_ids if str(rid).strip()
    ]
    favorite_ids: list[str] = [
        str(rid).strip()
        for rid in getattr(request_data.constraints, "favorite_recipe_ids", [])
        if str(rid).strip()
    ]
    diet_tags = _normalize_foodchat_tags(request_data.user_profile.diet)
    nutrition_profile = request_data.constraints.nutrition_profile
    randomize: bool = getattr(request_data, "randomize", True)

    _NUTRITION_POOL_MULTIPLIER = 5

    has_diet = bool(diet_tags)
    has_exclusions = bool(combined_exclusions)
    has_inclusions = bool(include_ingredients)
    has_favorites = bool(favorite_ids)

    if has_diet:
        diet_validation = """
    OPTIONAL MATCH (valid_tag:Tag)
    WHERE toLower(valid_tag.name) IN $diet_tags
    WITH collect(toLower(valid_tag.name)) AS valid_diet_tags
    """
        diet_tag_match = """
    OPTIONAL MATCH (r)-[:HAS_TAG]->(t:Tag)
    WITH r, valid_diet_tags, collect(toLower(t.name)) AS recipe_tags
    WHERE ALL(d IN valid_diet_tags WHERE d IN recipe_tags)
    """
    else:
        diet_validation = "WITH [] AS valid_diet_tags"
        diet_tag_match = ""

    if has_exclusions:
        exclusion_filter = """
    OPTIONAL MATCH (r)-[:HAS_INGREDIENT]->(i:Ingredient)
    WITH r, collect(i) AS ingredients
    WHERE NOT ANY(i IN ingredients WHERE
        ANY(ex IN $combined_exclusions WHERE toLower(i.name) CONTAINS ex)
        OR EXISTS {
            MATCH (i)-[:HAS_CLASS]->(:FoodOnClass)-[:SUBCLASS_OF*0..5]->(ancestor:FoodOnClass)
            WHERE ANY(ex IN $combined_exclusions WHERE toLower(ancestor.name) CONTAINS ex)
        }
    )
    WITH r, ingredients
    """
    else:
        exclusion_filter = "WITH r, [] AS ingredients"

    inclusion_score = (
        "size([i IN ingredients WHERE ANY(inc IN $include_ingredients WHERE toLower(i.name) CONTAINS inc)])"
        if has_inclusions else "0"
    )

    # Soft ranking boost for favorited recipes. Weight 10 vs 1 per include_ingredient
    # hit, so a favorite clearly outranks a single ingredient match. Computed after
    # the diet/allergen/exclusion filters, so a favorite that violates a hard
    # constraint never appears; exclude_recipe_ids also still removes favorites.
    favorite_boost = (
        "CASE WHEN coalesce(toString(r.recipe_id), toString(r.id), '') IN $favorite_recipe_ids"
        " THEN 10 ELSE 0 END"
        if has_favorites else "0"
    )

    neo4j_query = f"""
    {diet_validation}

    MATCH (r:Recipe)-[:HAS_TAG]->(dt:Tag)
    WHERE dt.category = 'dish-type' AND toLower(dt.name) = $dish_type
      AND r.instructions IS NOT NULL
      AND size(r.instructions) > 0
      AND toLower(coalesce(r.source, '')) <> 'recipe1m'
      AND {NEO4J_NOT_DISABLED}
      AND (size($exclude_ids) = 0 OR NOT coalesce(toString(r.recipe_id), toString(r.id), '') IN $exclude_ids)
      AND (size($allergen_labels) = 0 OR NONE(label IN
        coalesce(r.declared_allergens, []) +
        [(r)-[:HAS_INGREDIENT]->(:Ingredient)-[:HAS_ALLERGEN]->(allergen:Allergen) | allergen.name]
        WHERE toLower(label) IN $allergen_labels))

    WITH r, valid_diet_tags

    {diet_tag_match}

    {exclusion_filter}

    WITH r, {inclusion_score} AS include_score, {favorite_boost} AS favorite_boost

    ORDER BY CASE WHEN $randomize THEN favorite_boost ELSE favorite_boost + include_score END DESC,
             CASE WHEN $randomize THEN rand() ELSE (1.0 - include_score) END ASC
    LIMIT $fetch_limit

    OPTIONAL MATCH (r)-[:HAS_INGREDIENT_ORIGINAL]->(o:Ingredients_original)
    WITH r, collect(o.name) AS orig_ingredients

    RETURN coalesce(toString(r.recipe_id), toString(r.id)) AS recipe_id,
           r.title AS title,
           coalesce(r.declared_allergens, []) +
           [(r)-[:HAS_INGREDIENT]->(:Ingredient)-[:HAS_ALLERGEN]->(allergen:Allergen) | allergen.name] AS allergens,
           reduce(s = '', x IN orig_ingredients | CASE WHEN s = '' THEN x ELSE s + ', ' + x END) AS ingredients,
           reduce(s = '', x IN coalesce(r.instructions, []) | CASE WHEN s = '' THEN x ELSE s + ' ' + x END) AS directions
    """

    quotas = {k: max(0, int(v)) for k, v in request_data.quotas.items()}
    for slot in quotas:
        if quotas[slot] == 0:
            results[slot] = []
    if not any(quotas.values()):
        return results

    all_candidates: dict[str, list[dict]] = {}
    all_recipe_ids: list[str] = []
    running_exclude = list(exclude_ids)

    base_params = {
        "diet_tags": diet_tags,
        "combined_exclusions": combined_exclusions,
        "allergen_labels": allergen_labels,
        "include_ingredients": include_ingredients,
        "favorite_recipe_ids": favorite_ids,
        "randomize": randomize,
    }

    for slot, quota in quotas.items():
        if quota == 0:
            all_candidates[slot] = []
            continue

        db_tag = _SLOT_TO_DB_TAG.get(slot.strip().casefold(), slot.strip().casefold())
        fetch_limit = quota * _NUTRITION_POOL_MULTIPLIER if nutrition_profile else quota

        t0 = time.monotonic()
        rows = run_query(neo4j_query, {
            **base_params,
            "dish_type": db_tag,
            "fetch_limit": fetch_limit,
            "exclude_ids": running_exclude,
        })
        logger.info("Neo4j slot=%s db_tag=%s rows=%d in %.2fs", slot, db_tag, len(rows), time.monotonic() - t0)

        candidates: list[dict] = []
        for row in rows:
            recipe_id = str(row.get("recipe_id") or "").strip()
            title = str(row.get("title") or "").strip()
            if not recipe_id or not title:
                continue
            candidates.append({
                **recipe_allergen_fields(row.get("allergens")),
                "recipe_id": recipe_id,
                "title": title,
                "ingredients": str(row.get("ingredients") or ""),
                "directions": str(row.get("directions") or ""),
                "dish_type": slot,
            })
            all_recipe_ids.append(recipe_id)

        running_exclude = running_exclude + [c["recipe_id"] for c in candidates]
        all_candidates[slot] = candidates

    nutrition_map: dict = {}
    if all_recipe_ids:
        t2 = time.monotonic()
        nutrition_map = get_recipe_nutrition_batch(all_recipe_ids)
        logger.info("Postgres nutrition batch ids=%d in %.2fs", len(all_recipe_ids), time.monotonic() - t2)
        for slot_candidates in all_candidates.values():
            for c in slot_candidates:
                c["_nutrition_raw"] = nutrition_map.get(c["recipe_id"])

    def _passes_nutrition(c: dict) -> bool:
        raw = c.get("_nutrition_raw")
        if not raw:
            return True
        nutrients = raw.get("total_nutrients_per_serving") or raw.get("total_nutrients") or {}
        if not isinstance(nutrients, dict):
            return True

        def _val(*keys: str) -> float | None:
            for k in keys:
                v = nutrients.get(k)
                if v is not None:
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        pass
            return None

        np = nutrition_profile
        kcal = _val("energy_kcal", "calories")
        protein = _val("protein_g")
        carbs = _val("carbohydrate_g", "carbs_g")
        fat = _val("fat_g")
        if np.min_calories is not None and kcal is not None and kcal < np.min_calories:
            return False
        if np.max_calories is not None and kcal is not None and kcal > np.max_calories:
            return False
        if np.min_protein_g is not None and protein is not None and protein < np.min_protein_g:
            return False
        if np.max_protein_g is not None and protein is not None and protein > np.max_protein_g:
            return False
        if np.min_carbs_g is not None and carbs is not None and carbs < np.min_carbs_g:
            return False
        if np.max_carbs_g is not None and carbs is not None and carbs > np.max_carbs_g:
            return False
        if np.min_fat_g is not None and fat is not None and fat < np.min_fat_g:
            return False
        if np.max_fat_g is not None and fat is not None and fat > np.max_fat_g:
            return False
        return True

    for slot, candidates in all_candidates.items():
        safe_quota = quotas[slot]

        if nutrition_profile:
            candidates = [c for c in candidates if _passes_nutrition(c)]

        slot_results: list[dict] = []
        for c in candidates[:safe_quota]:
            raw = c.pop("_nutrition_raw", None)
            nutrition_out: dict | None = None
            if raw:
                nutrients = raw.get("total_nutrients_per_serving") or raw.get("total_nutrients") or {}
                if isinstance(nutrients, dict):
                    def _pick(*keys: str) -> float | None:
                        for k in keys:
                            v = nutrients.get(k)
                            if v is not None:
                                try:
                                    return float(v)
                                except (TypeError, ValueError):
                                    pass
                        return None
                    nutrition_out = {
                        "calories": _pick("energy_kcal", "calories"),
                        "protein_g": _pick("protein_g"),
                        "carbs_g": _pick("carbohydrate_g", "carbs_g"),
                        "fat_g": _pick("fat_g"),
                    }
            c["nutrition"] = nutrition_out
            slot_results.append(c)

        results[slot] = slot_results

    return results
