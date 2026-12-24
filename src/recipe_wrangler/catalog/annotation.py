"""Recipe annotation — the shared core.

Lives in the package rather than in ``scripts/`` because two callers need it:

- ``scripts/catalog/annotate_recipes.py``, annotating the stored corpus in bulk;
- the API, suggesting annotations for a recipe *being created*, before anything
  is persisted, so a person can accept or correct them.

The second case is why suggestions are returned rather than applied. A value a
user confirmed is better evidence than a value a model produced, and the
distinction is recorded: confirmed annotations carry ``method="user_confirmed"``
in ``annotation_evidence``, model ones carry ``method="model"``. Both are
constrained to the same closed vocabulary — confirmation lets a user pick a
different valid value, not invent one.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Iterable

from recipe_wrangler.catalog import sources as S
from recipe_wrangler.catalog import vocabularies as V
from recipe_wrangler.utils.model_registry import from_env

logger = logging.getLogger(__name__)

MODEL_FACETS: tuple[str, ...] = (
    "course_types",
    "cuisines",
    "flavor_profiles",
    "moods",
)
DERIVED_FACETS: tuple[str, ...] = ("food_groups",)

DEFAULT_MODEL = from_env("ANNOTATION_MODEL", default="openai/gpt-oss-120b")


def vocabulary_block() -> str:
    """The closed vocabularies the model must choose from."""
    lines: list[str] = []
    for facet in MODEL_FACETS:
        if facet == "course_types":
            values = S.COURSE_TYPES
            description = "Course or meal role of the finished recipe."
        else:
            spec = V.FACETS[facet]
            values, description = spec["values"], spec["description"]
        lines.append(f"{facet} — {description}")
        lines.append(f"  allowed values: {', '.join(values)}")
    return "\n".join(lines)


SYSTEM_PROMPT = f"""You classify recipes into a fixed set of facets.

Rules, in order of importance:
1. Use ONLY values from the allowed lists below. Never invent a value, never
   return a variant spelling, never combine two values with a slash.
2. If the evidence does not clearly support a value, return an empty list for
   that facet. An empty answer is correct and useful; a guess is not.
3. Judge the dish as a whole, from its title and ingredients. Do not infer a
   cuisine from a single ingredient — olive oil does not make a dish Italian,
   and soy sauce does not make it Chinese.
4. Assign at most 1 course_type, 2 cuisines, 4 flavor_profiles, and 2 moods.
5. confidence is your own 0-1 estimate that the whole assignment is right.
6. Use main-dish only for a recipe that is a complete plate on its own. A bare
   sauce, gravy, marinade, rub, seasoning, bread, plain grain or potato side, or
   vegetable-only side is a side. Pasta with its sauce, meatballs, fishcakes,
   fritters, falafel, dumplings and sausage rolls are main dishes.

{vocabulary_block()}

Respond with JSON only, no prose:
{{"course_types": [], "cuisines": [], "flavor_profiles": [], "moods": [],
  "confidence": 0.0}}"""


def build_user_prompt(
    *,
    title: str,
    ingredients: Iterable[str] = (),
    description: str | None = None,
    tags: Iterable[str] = (),
    source: str | None = None,
) -> str:
    """The per-recipe half of the prompt."""
    parts = [f"Title: {title}"]

    names = [str(i).strip() for i in ingredients if str(i or "").strip()]
    if names:
        parts.append(f"Ingredients: {', '.join(names[:40])}")
    if description:
        parts.append(f"Description: {str(description)[:400]}")

    prior = V.SOURCE_CUISINE_PRIOR.get(str(source or ""))
    if prior:
        parts.append(
            f"Source hint: this recipe comes from a {prior} collection. Treat as"
            " a prior, not a certainty."
        )

    clean_tags = [t for t in tags if t and not str(t).startswith(("source:", "type:"))]
    if clean_tags:
        parts.append(f"Existing tags: {', '.join(map(str, clean_tags[:15]))}")

    return "\n".join(parts)


#: Longest pause between attempts. The bulk backfill retries through Groq
#: rate limits; an interactive caller (/profile, create) passes fewer attempts.
MAX_BACKOFF_SECONDS = 4.0


def call_model(
    user_prompt: str,
    *,
    model: str = DEFAULT_MODEL,
    temperature: float = 0.0,
    attempts: int = 4,
) -> dict[str, Any]:
    """Ask Groq for one recipe's annotation, retrying on transient failures.

    Concurrency pushes Groq into rate-limiting (429) and the occasional
    truncated response; without retries those became permanent losses — a run
    at 8 workers silently dropped 569 of 7,221 recipes.

    Each attempt is bounded (RW_LLM_TIMEOUT_S) and the client's own retries
    are off, so ``attempts`` is the whole retry budget: it used to be four
    attempts of up to three client tries of 60 s each, on the event loop.
    """
    from langchain_groq import ChatGroq

    from recipe_wrangler.utils.llm_limits import llm_timeout

    llm = ChatGroq(model=model, temperature=temperature, timeout=llm_timeout(), max_retries=0)
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            response = llm.invoke([("system", SYSTEM_PROMPT), ("human", user_prompt)])
            text = str(getattr(response, "content", response)).strip()
            if text.startswith("```"):
                text = text.split("```")[1].removeprefix("json").strip()
            return json.loads(text)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt == attempts - 1:
                break
            time.sleep(min(2**attempt, MAX_BACKOFF_SECONDS))
    raise last if last else RuntimeError("model call failed")


def validate_facets(
    raw: dict[str, Any], *, facets: Iterable[str] = MODEL_FACETS
) -> tuple[dict[str, list[str]], float | None]:
    """Keep only in-vocabulary values; return them with the model's confidence.

    Anything outside the vocabulary is discarded rather than coerced — that is
    what keeps the facet browsable.
    """
    confidence = raw.get("confidence")
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = None

    out: dict[str, list[str]] = {}
    for facet in facets:
        if facet not in MODEL_FACETS:
            continue
        proposed = raw.get(facet) or []
        values = (
            S.canonical_course_types(proposed)
            if facet == "course_types"
            else V.validate_values(facet, proposed)
        )
        if values:
            out[facet] = values
    return out, confidence


def suggest(
    *,
    title: str,
    ingredients: Iterable[str] = (),
    description: str | None = None,
    tags: Iterable[str] = (),
    source: str | None = None,
    model: str = DEFAULT_MODEL,
    temperature: float = 0.0,
    facets: Iterable[str] = MODEL_FACETS,
    attempts: int = 2,
) -> tuple[dict[str, list[str]], float | None]:
    """Annotate an unsaved draft. Returns (facet values, confidence).

    Interactive (a user is waiting on /profile or the draft form), so two
    attempts, not the backfill's four.
    """
    prompt = build_user_prompt(
        title=title,
        ingredients=ingredients,
        description=description,
        tags=tags,
        source=source,
    )
    return validate_facets(
        call_model(prompt, model=model, temperature=temperature, attempts=attempts), facets=facets
    )



def _name_group_support(names: Iterable[str]) -> dict[str, list[str]]:
    """Groups that ingredient names state outright, with the names that state them."""
    support: dict[str, set[str]] = {}
    for name in names or ():
        for group in V.name_food_groups(str(name)):
            support.setdefault(group, set()).add(str(name))
    return {group: sorted(found) for group, found in support.items()}


def derive_food_groups(doc: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Food groups from FoodOn ancestry — deterministic, no model.

    Lives here rather than in the annotation script because the commit path
    needs it too: a recipe created through the API is annotated at write time,
    and a derivation that only ran in an offline backfill left every new recipe
    without food groups until someone remembered to run it.

    Each evidence entry records the exact ontology classes that produced the
    group, so any assignment can be traced back to the ingredient that caused
    it rather than taken on trust. That traceability is why this facet is
    derived and never model-assigned: a guessed food group is indistinguishable
    from a known one once it is in the index.

    Returns empty when the ingredients carry no FoodOn ancestry — which is the
    normal state for a just-created recipe, whose ingredients have not been
    linked into the taxonomy yet. An empty result is a gap to be filled later,
    not a classification of "no food groups".
    """
    paths = doc.get("ingredient_foodon_paths") or []
    if paths:
        groups, support = V.food_groups_from_ingredient_paths(paths)
        rejected = V.rejected_food_groups_from_ingredient_paths(
            paths, doc.get("ingredient_names") or ()
        )
        existing_groups = set(doc.get("existing_food_groups") or [])
        groups = set(existing_groups - rejected if existing_groups else set(groups))
        named = _name_group_support(doc.get("ingredient_names"))
        groups = sorted(groups | set(named))
        evidence = [
            V.evidence_entry(
                "food_groups",
                group,
                method="foodon_derived",
                confidence=1.0,
                sources=["foodon"],
                foodon_ids=sorted(support[group]["foodon_ids"]),
                supporting_ingredients=sorted(support[group]["ingredients"]),
            )
            for group in groups
            if group in support
        ]
        evidence.extend(
            V.evidence_entry(
                "food_groups",
                group,
                method="ingredient_name",
                confidence=1.0,
                sources=["ingredient_name"],
                supporting_ingredients=named[group],
            )
            for group in groups
            if group in named and group not in support
        )
        newly_supported = {entry["value"] for entry in evidence}
        evidence.extend(
            entry
            for entry in doc.get("existing_annotation_evidence") or []
            if entry.get("facet") == "food_groups"
            and entry.get("value") in groups
            and entry.get("value") not in newly_supported
        )
        return groups, evidence

    ancestors = doc.get("ingredient_class_ancestors") or []
    named = _name_group_support(doc.get("ingredient_names"))
    groups = sorted(
        set(V.food_groups_from_foodon(ancestors))
        | set(doc.get("existing_food_groups") or [])
        | set(named)
    )

    by_group: dict[str, list[str]] = {}
    for raw in ancestors:
        normalized = V._normalize_foodon_id(raw)
        group = V.FOODON_ID_TO_FOOD_GROUP.get(normalized)
        if group:
            by_group.setdefault(group, []).append(normalized)

    evidence = [
        V.evidence_entry(
            "food_groups",
            group,
            method="foodon_derived",
            confidence=1.0,
            sources=["foodon"],
            foodon_ids=sorted(set(by_group.get(group, []))),
        )
        for group in groups
        if group in by_group
    ]
    evidence.extend(
        V.evidence_entry(
            "food_groups",
            group,
            method="ingredient_name",
            confidence=1.0,
            sources=["ingredient_name"],
            supporting_ingredients=named[group],
        )
        for group in groups
        if group in named and group not in by_group
    )
    supported = {entry["value"] for entry in evidence}
    evidence.extend(
        entry
        for entry in doc.get("existing_annotation_evidence") or []
        if entry.get("facet") == "food_groups"
        and entry.get("value") in groups
        and entry.get("value") not in supported
    )
    return groups, evidence

def evidence_for(
    values: dict[str, list[str]],
    *,
    method: str,
    confidence: float | None = None,
    model: str | None = None,
) -> list[dict[str, Any]]:
    """Provenance records for a set of accepted facet values.

    ``method`` distinguishes how a value was arrived at — ``"model"`` for an
    unreviewed suggestion, ``"user_confirmed"`` where a person accepted or
    chose it. The second is stronger evidence and later passes must not
    overwrite it. ``model`` names the model behind ``method="model"`` values.
    """
    return [
        V.evidence_entry(facet, value, method=method, confidence=confidence, model=model)
        for facet, vals in values.items()
        for value in vals
    ]
