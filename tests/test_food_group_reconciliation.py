"""A food group the question rules out is never a required food group.

Prod, 2026-12-26: "warming lentil soup without dairy for a cold evening, under
40 minutes" was read as diet=[dairy_free] AND food_groups=[dairy]. food_groups
is a hard "must contain" filter, so the search found nothing (and so did the
stream), while "lentil soup" alone found 28.
"""

from __future__ import annotations

import ast
import asyncio
import copy
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from recipe_wrangler.api import guards
from recipe_wrangler.api.routers import recipes as R
from recipe_wrangler.catalog.vocabularies import FOOD_GROUPS
from recipe_wrangler.schemas.models import RecipeSearchRequest
from recipe_wrangler.tools import extraction_cache as XC
from recipe_wrangler.tools import food_group_reconciliation as FG
from recipe_wrangler.tools import recipe_search_constraints as rsc
from recipe_wrangler.utils import recipe_cache
from recipe_wrangler.utils.diet_tags import DIET_TAG_NAMES
from recipe_wrangler.utils.food_ontology import CANONICAL_ALLERGEN_IDS

PROD_QUESTION = "warming lentil soup without dairy for a cold evening, under 40 minutes"


def _reading(**overrides: Any) -> dict[str, Any]:
    reading = rsc._empty_constraints()
    reading.update(overrides)
    return reading


def _prod_reading() -> dict[str, Any]:
    """The reading prod logged for PROD_QUESTION."""
    return _reading(
        diet=["dairy_free"],
        dish_types=["soup"],
        preferred_ingredients=["lentil"],
        moods=["warming"],
        food_groups=["dairy"],
        max_duration_minutes=40,
    )


def _groups(question: str, **reading: Any) -> list[str]:
    return FG.reconcile_reading(question, _reading(**reading))[0]["food_groups"]


# ------------------------------------------------------------ the prod case --

def test_the_prod_reading_no_longer_requires_dairy():
    reading = _prod_reading()
    before = copy.deepcopy(reading)
    out, change = FG.reconcile_reading(PROD_QUESTION, reading)
    assert out["food_groups"] == []
    assert change.dropped_food_groups == {"dairy": "diet:dairy_free"}
    # Everything else is the model's reading, untouched.
    assert out["diet"] == ["dairy_free"] and not change.added_diet and not change.added_allergens
    assert {k: v for k, v in out.items() if k != "food_groups"} == {
        k: v for k, v in before.items() if k != "food_groups"
    }
    assert reading == before  # the input (maybe a cached value) is not modified


def test_reconciling_is_idempotent():
    once, _ = FG.reconcile_reading(PROD_QUESTION, _prod_reading())
    twice, change = FG.reconcile_reading(PROD_QUESTION, once)
    assert twice == once and not change


def test_the_question_alone_is_enough_when_no_diet_was_extracted():
    out, change = FG.reconcile_reading(PROD_QUESTION, _reading(food_groups=["dairy"], dish_types=["soup"]))
    assert out["food_groups"] == []
    # "Without dairy" now excludes dairy instead of only no longer requiring it.
    assert out["diet"] == ["dairy_free"] and change.added_diet == ["dairy_free"]


# --------------------------------------------------------------------- diets --

def test_vegan_rules_out_every_animal_group_and_keeps_the_rest():
    groups = ["dairy", "eggs", "meat", "poultry", "fish", "seafood", "legumes", "grains", "vegetables"]
    assert _groups("vegan dinner", diet=["vegan"], food_groups=groups) == ["legumes", "grains", "vegetables"]


@pytest.mark.parametrize("diet, dropped, kept", [
    ("vegetarian", ["meat", "poultry", "fish", "seafood"], ["dairy", "eggs", "legumes"]),
    ("pescatarian_safe", ["meat", "poultry"], ["fish", "seafood", "dairy", "eggs"]),
    ("dairy_free", ["dairy"], ["eggs", "meat", "nuts_and_seeds"]),
    ("nut_free", ["nuts_and_seeds"], ["dairy", "legumes"]),
    ("gluten_free", [], ["grains", "dairy"]),  # rice, maize and quinoa are grains
])
def test_each_diet_drops_only_what_it_excludes(diet, dropped, kept):
    assert _groups("recipes", diet=[diet], food_groups=[*dropped, *kept]) == kept


def test_a_gluten_free_grain_bowl_keeps_grains():
    assert _groups("gluten-free grain bowl", diet=["gluten_free"], food_groups=["grains"]) == ["grains"]


def test_every_diet_tag_is_classified_and_every_group_is_real():
    assert set(DIET_TAG_NAMES) == set(FG.DIET_EXCLUDED_FOOD_GROUPS) | set(FG.GROUP_NEUTRAL_DIETS)
    named = {g for groups in FG.DIET_EXCLUDED_FOOD_GROUPS.values() for g in groups}
    named |= set(FG.FOOD_GROUP_ALLERGENS) | set(FG.FOOD_GROUP_WORDS)
    assert named <= set(FOOD_GROUPS)
    assert set(FG.FOOD_GROUP_WORDS) == set(FOOD_GROUPS)
    allergens = {a for needed in FG.FOOD_GROUP_ALLERGENS.values() for a in needed}
    allergens |= {a for added in FG.NEGATION_ADDS_ALLERGENS.values() for a in added}
    assert allergens <= set(CANONICAL_ALLERGEN_IDS)
    assert set(FG.NEGATION_ADDS_DIET.values()) <= set(DIET_TAG_NAMES)


# ----------------------------------------------------------------- allergens --

@pytest.mark.parametrize("allergens, group", [
    (["milk"], "dairy"),
    (["egg"], "eggs"),
    (["fish"], "fish"),
    (["crustacean_shellfish", "molluscs"], "seafood"),
    (["peanut", "tree_nut"], "nuts_and_seeds"),
    # Spellings a cached or older reading may carry fold the same way.
    (["Dairy"], "dairy"),
    (["lactose"], "dairy"),
    (["shellfish"], "seafood"),
])
def test_an_allergen_exclusion_rules_out_its_group(allergens, group):
    assert _groups("recipes", allergens=allergens, food_groups=[group, "vegetables"]) == ["vegetables"]


@pytest.mark.parametrize("allergens, group", [
    # "Seafood risotto, allergic to prawns" still wants mussels and squid.
    (["crustacean_shellfish"], "seafood"),
    (["molluscs"], "seafood"),
    # A peanut allergy leaves tree nuts and seeds.
    (["peanut"], "nuts_and_seeds"),
    (["gluten", "wheat"], "grains"),
    (["soy"], "legumes"),
])
def test_one_kind_alone_leaves_the_group(allergens, group):
    assert _groups("seafood risotto, allergic to prawns", allergens=allergens, food_groups=[group]) == [group]


# ------------------------------------------------------ excluded ingredients --

@pytest.mark.parametrize("excluded, group", [
    (["dairy"], "dairy"),
    (["Dairy products"], "dairy"),
    (["eggs"], "eggs"),
    (["meat"], "meat"),
    (["red meat"], "meat"),
    (["poultry"], "poultry"),
    (["shellfish"], "seafood"),
    (["nuts"], "nuts_and_seeds"),
])
def test_an_excluded_ingredient_naming_the_group_rules_it_out(excluded, group):
    assert _groups("recipes", excluded_ingredients=excluded, food_groups=[group]) == []


@pytest.mark.parametrize("excluded, group", [
    (["mussels"], "seafood"),   # seafood without mussels
    (["milk"], "dairy"),        # a dairy dessert without milk can still have cheese
    (["chicken"], "poultry"),   # turkey and duck are poultry
    (["peanuts"], "nuts_and_seeds"),
    (["fish sauce"], "fish"),
])
def test_a_single_food_does_not_rule_out_its_group(excluded, group):
    assert _groups("recipes", excluded_ingredients=excluded, food_groups=[group]) == [group]


# ----------------------------------------------------- negation in the text --

@pytest.mark.parametrize("question, group", [
    ("lentil soup without dairy", "dairy"),
    ("lentil soup without any dairy please", "dairy"),
    ("pasta with no meat", "meat"),
    ("no-dairy pancakes", "dairy"),
    ("dairy-free dessert", "dairy"),
    ("dairy free dessert", "dairy"),
    ("dairy\u2011free dessert", "dairy"),  # a non-breaking hyphen
    ("egg-free cake", "eggs"),
    ("eggless cake", "eggs"),
    ("meatless monday dinner", "meat"),
    ("non-dairy ice cream", "dairy"),
    ("cake free of eggs", "eggs"),
    ("soup free from dairy", "dairy"),
    ("curry, leave out the fish", "fish"),
    ("salad but skip nuts", "nuts_and_seeds"),
    ("nut-free snack", "nuts_and_seeds"),
    ("stew w/o meat", "meat"),
    ("dinner for someone allergic to fish", "fish"),
    ("shellfish allergy friendly paella", "seafood"),
    ("brunch, no eggs, under 20 minutes", "eggs"),
    ("lentil soup no dairy 30 min", "dairy"),
    ("sugar-free jam", "sugars"),
])
def test_negation_phrasings(question, group):
    assert group in FG.negated_food_groups(question)
    assert _groups(question, food_groups=[group]) == []


@pytest.mark.parametrize("question, negated", [
    ("soup without dairy or eggs", {"dairy", "eggs"}),
    ("cake without dairy, eggs or nuts", {"dairy", "eggs", "nuts_and_seeds"}),
    ("no meat, fish recipes", {"meat"}),               # fish is wanted
    ("no meat or fish sauce", {"meat"}),               # fish sauce is not fish
    ("salmon with no dairy and fish sauce", {"dairy"}),
    ("with fish and no dairy", {"dairy"}),
])
def test_lists_negate_only_their_own_group_words(question, negated):
    assert set(FG.negated_food_groups(question)) == negated


@pytest.mark.parametrize("question, group", [
    ("a dairy-rich breakfast", "dairy"),
    ("a dairy rich breakfast", "dairy"),
    ("breakfast rich in dairy, no eggs", "dairy"),
    ("fruit salad with no added sugar", "fruit"),
    ("dessert with no added sugars", "sugars"),   # deliberately narrow: "added" sits between
    ("fish curry without fish sauce", "fish"),
    ("stir fry with no egg noodles", "eggs"),
    ("roast vegetables, no vegetable oil", "vegetables"),
    ("free-range eggs for brunch", "eggs"),
    ("no more fish please", "fish"),
    ("no-bake fruit dessert", "fruit"),
    ("soup with no meatballs", "meat"),
    ("no eggplant, eggs welcome", "eggs"),
])
def test_loose_matches_keep_the_group(question, group):
    assert group not in FG.negated_food_groups(question)
    assert _groups(question, food_groups=[group]) == [group]


# ---------------------------------------------- adding the missing exclusion --

@pytest.mark.parametrize("question, field, added", [
    ("lentil soup without dairy", "diet", ["dairy_free"]),
    ("snack without nuts", "diet", ["nut_free"]),
    ("brunch with no eggs", "allergens", ["egg"]),
    ("curry, no fish", "allergens", ["fish"]),
    ("paella without shellfish", "allergens", ["crustacean_shellfish", "molluscs"]),
    ("pasta with no seafood", "allergens", ["crustacean_shellfish", "molluscs"]),
])
def test_a_negated_group_with_nothing_excluding_it_gets_its_exclusion(question, field, added):
    out, change = FG.reconcile_reading(question, _reading())
    assert out[field] == added
    assert (change.added_diet if field == "diet" else change.added_allergens) == added


def test_no_meat_adds_nothing():
    # Fish? Poultry? The question does not say, and there is no meat allergen.
    out, change = FG.reconcile_reading("pasta with no meat", _reading(food_groups=["meat"]))
    assert out["diet"] == [] and out["allergens"] == [] and out["food_groups"] == []
    assert not change.added_diet and not change.added_allergens


@pytest.mark.parametrize("question, reading", [
    ("lentil soup without dairy", dict(diet=["dairy_free"])),
    ("lentil soup without dairy", dict(diet=["vegan"])),
    ("lentil soup without dairy", dict(allergens=["milk"])),
    ("brunch with no eggs", dict(allergens=["egg"])),
    ("snack without nuts", dict(allergens=["peanut", "tree_nut"])),
    ("brunch with no eggs", dict(excluded_ingredients=["eggs"])),
])
def test_nothing_is_added_when_the_reading_already_excludes_it(question, reading):
    out, change = FG.reconcile_reading(question, _reading(**reading))
    assert not change.added_diet and not change.added_allergens
    assert out["diet"] == reading.get("diet", []) and out["allergens"] == reading.get("allergens", [])
    assert out["excluded_ingredients"] == reading.get("excluded_ingredients", [])


@pytest.mark.parametrize("question, excluded", [
    ("soup without dairy", ["dairy"]),
    ("vegan dessert under 30 min, no nuts", ["nuts"]),
])
def test_an_excluded_ingredient_naming_the_group_counts_as_excluding_it(question, excluded):
    # The model's own way of saying it: only a reading with nothing at all
    # for the group gets an exclusion added.
    out, change = FG.reconcile_reading(question, _reading(excluded_ingredients=excluded))
    assert not change and out["diet"] == [] and out["excluded_ingredients"] == excluded


# -------------------------------------------------------------------- prompt --

def test_the_prompts_say_food_groups_must_be_present_and_never_negated():
    human = rsc.EXTRACT_CONSTRAINTS_HUMAN_PROMPT
    assert "food_groups are groups the recipe must contain" in human
    assert '"lentil soup without dairy" means diet=["dairy_free"] and food_groups=[]' in human
    assert 'food_groups=[]' in rsc.EXTRACT_CONSTRAINTS_JSON_HUMAN_PROMPT
    description = rsc.ExtractConstraintsOutput.model_json_schema()["properties"]["food_groups"]["description"]
    assert "must contain" in description and "avoid" in description
    # Both prompts still format: no stray braces.
    for prompt in (human, rsc.EXTRACT_CONSTRAINTS_JSON_HUMAN_PROMPT):
        assert prompt.format(schema="S", question="Q")


def test_the_new_code_parses_as_python_3_10():
    root = Path(__file__).resolve().parents[1] / "src" / "recipe_wrangler"
    for relative in ("tools/food_group_reconciliation.py", "tools/recipe_search_constraints.py",
                     "tools/extraction_cache.py", "api/routers/recipes.py"):
        ast.parse((root / relative).read_text(encoding="utf-8"), feature_version=(3, 10))


# ------------------------------------------------------- through the router --

class Extractor:
    def __init__(self, reading: dict[str, Any]):
        self.reading = reading
        self.calls: list[str] = []

    def run_extract_constraints(self, question: str) -> dict[str, Any]:
        self.calls.append(question)
        return {"query_constraints": copy.deepcopy(self.reading), "model_answered": True}


class FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}

    def get(self, key):
        return self.data.get(key)

    def setex(self, key, ttl, value):
        self.data[key] = value


@pytest.fixture
def wired(monkeypatch):
    for name in ("NLQ_CACHE_ENABLED", "NLQ_CACHE_TTL_S", "NLQ_CACHE_L1_SIZE", "NLQ_CACHE_L1_TTL_S"):
        monkeypatch.delenv(name, raising=False)
    state = SimpleNamespace(extractor=Extractor(_prod_reading()), es_calls=[], redis=FakeRedis())

    def es(constraints):
        state.es_calls.append(constraints)
        return {"results": [{"recipe_id": "r1", "title": "Red lentil soup"}], "total": 1, "facets": {}}

    monkeypatch.setattr(R, "get_recipe_constraint_extractor", lambda: state.extractor)
    monkeypatch.setattr(R, "search_recipes_es", es)
    monkeypatch.setattr(R, "report_search", lambda **kw: None)
    monkeypatch.setattr(R, "_catalog_count", lambda: 7628)
    monkeypatch.setattr(recipe_cache, "raw_cache_get", state.redis.get)
    monkeypatch.setattr(recipe_cache, "raw_cache_setex", state.redis.setex)
    monkeypatch.setattr(recipe_cache, "_is_enabled", lambda: True)
    XC.EXTRACTION_CACHE.clear()
    XC.prompt_fingerprint.cache_clear()
    guards.MODEL_BUDGET.reset()
    yield state
    XC.EXTRACTION_CACHE.clear()
    guards.MODEL_BUDGET.reset()


async def _search(question: str, **payload: Any):
    seen: list[tuple[str, str, dict[str, Any]]] = []
    request = RecipeSearchRequest(question=question, **payload)
    prepared = await R._prepare_recipe_search(request, None)
    outcome = await R._run_recipe_search(request, prepared, lambda s, st, **f: seen.append((s, st, f)))
    understand = next(f for s, st, f in seen if (s, st) == ("understand", "done"))
    return outcome, understand


def test_the_prod_question_searches_without_requiring_dairy(wired):
    body = asyncio.run(R.recipe_search(RecipeSearchRequest(question=PROD_QUESTION)))
    assert body["results"]
    (sent,) = wired.es_calls
    assert sent.food_groups == []   # neither the model's "dairy" nor the word in the question
    assert sent.diet_tags == ["dairy_free"]
    assert sent.dish_types == ["soup"] and sent.moods == ["warming"] and sent.max_duration_minutes == 40


def test_the_stream_shows_the_corrected_reading(wired):
    _, understand = asyncio.run(_search(PROD_QUESTION))
    understood = understand["understood"]
    assert understood["food_groups"] == []
    assert understood["diet"] == ["dairy_free"]
    assert understood["moods"] == ["warming"] and understood["max_minutes"] == 40
    assert wired.es_calls[0].food_groups == []


def test_the_recovery_pass_does_not_bring_the_negated_group_back(wired):
    # The model extracted nothing about dairy; the question still says "dairy".
    wired.extractor = Extractor(_reading(dish_types=["soup"], preferred_ingredients=["lentil"]))
    _, understand = asyncio.run(_search("lentil soup without dairy"))
    sent = wired.es_calls[0]
    assert sent.food_groups == [] and sent.diet_tags == ["dairy_free"]
    assert understand["understood"]["food_groups"] == []
    assert understand["understood"]["diet"] == ["dairy_free"]


def test_a_requested_group_still_filters(wired):
    wired.extractor = Extractor(_reading(food_groups=["dairy"], dish_types=["breakfast"]))
    _, understand = asyncio.run(_search("a dairy-rich breakfast"))
    assert wired.es_calls[0].food_groups == ["dairy"]
    assert understand["understood"]["food_groups"] == ["dairy"]


def test_a_wrong_reading_already_in_redis_is_corrected_on_read(wired):
    # Another pod cached the prod reading before this fix: food_groups=[dairy].
    key = R._reading_cache_key(PROD_QUESTION)
    stored = json.dumps(_prod_reading(), ensure_ascii=False, sort_keys=True)
    wired.redis.data[key] = stored

    outcome, understand = asyncio.run(_search(PROD_QUESTION))

    assert wired.extractor.calls == []          # no model call, nothing charged
    assert understand["cached"] is True
    assert understand["understood"]["food_groups"] == []
    assert wired.es_calls[0].food_groups == [] and wired.es_calls[0].diet_tags == ["dairy_free"]
    assert outcome.body["results"]
    # The stored value is the model's reading; the correction happens on use.
    assert wired.redis.data[key] == stored


def test_a_fresh_reading_is_cached_as_the_model_gave_it_and_corrected_each_time(wired):
    asyncio.run(R.recipe_search(RecipeSearchRequest(question=PROD_QUESTION)))
    asyncio.run(R.recipe_search(RecipeSearchRequest(question=PROD_QUESTION, offset=10, limit=10)))
    assert wired.extractor.calls == [PROD_QUESTION]
    cached = json.loads(wired.redis.data[R._reading_cache_key(PROD_QUESTION)])
    assert cached["food_groups"] == ["dairy"]
    assert [c.food_groups for c in wired.es_calls] == [[], []]
    assert [dataclasses.asdict(c)["diet_tags"] for c in wired.es_calls] == [["dairy_free"]] * 2


def test_the_callers_own_food_group_chip_is_left_alone(wired):
    wired.extractor = Extractor(_reading(food_groups=["dairy"], diet=["dairy_free"]))
    asyncio.run(R.recipe_search(RecipeSearchRequest(question="soup without dairy", food_groups=["legumes"])))
    assert wired.es_calls[0].food_groups == ["legumes"]


def test_the_reconciliation_is_logged(wired, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger=R.logger.name):
        asyncio.run(R.recipe_search(RecipeSearchRequest(question=PROD_QUESTION)))
    lines = [r.getMessage() for r in caplog.records if "reconciled the reading" in r.getMessage()]
    assert len(lines) == 1 and '"dropped_food_groups": {"dairy": "diet:dairy_free"}' in lines[0]
