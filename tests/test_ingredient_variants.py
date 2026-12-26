"""Ingredient names match in either number on an index that does not stem.

Prod, 2026-12-26 (recipes_v8_20261211, nested match_phrase on
ingredients.name): lentil 5 / lentils 271, mushroom 26 / mushrooms 568,
tomato 776 / tomatoes 1752. "warming lentil soup without dairy ..." required
the ingredient "lentil" and found nothing; "no mushrooms" read as "mushroom"
let the "mushrooms" recipes through.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest

from recipe_wrangler.api.routers.tools import MealPlanRequest, MealSlotRequest, _filters, _validate_options
from recipe_wrangler.catalog import foodchat
from recipe_wrangler.tools import es_recipe_search as search
from recipe_wrangler.utils.ingredient_variants import (
    IRREGULAR_PLURALS,
    NO_SINGULAR,
    UNINFLECTED,
    ingredient_name_variants as variants,
    ingredient_phrase_query,
)


def _phrases(node: Any) -> set[str]:
    """Every match_phrase value on an ingredient field, anywhere in a clause tree."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "match_phrase" and isinstance(value, dict):
                for field, query in value.items():
                    if field.startswith("ingredients"):
                        found.add(query["query"] if isinstance(query, dict) else query)
            else:
                found |= _phrases(value)
    elif isinstance(node, list):
        for item in node:
            found |= _phrases(item)
    return found


# --------------------------------------------------------- the generator --

@pytest.mark.parametrize("name, expected", [
    ("lentil", ("lentil", "lentils")),
    ("lentils", ("lentils", "lentil")),
    ("red lentil", ("red lentil", "red lentils")),       # only the last word
    ("Red  Lentils", ("red lentils", "red lentil")),     # case and spacing folded
    ("egg", ("egg", "eggs")),
    ("eggs", ("eggs", "egg")),
    ("onion", ("onion", "onions")),
    ("onions", ("onions", "onion")),
    ("peanut", ("peanut", "peanuts")),
    ("almonds", ("almonds", "almond")),
    ("mushroom", ("mushroom", "mushrooms")),
    ("mushrooms", ("mushrooms", "mushroom")),
    ("berry", ("berry", "berries")),                     # consonant + y
    ("turkey", ("turkey", "turkeys")),                   # vowel + y
    ("peach", ("peach", "peaches")),
    ("radishes", ("radishes", "radish")),
    ("pea", ("pea", "peas")),
    ("peas", ("peas", "pea")),
    ("cloves", ("cloves", "clove")),
    ("avocados", ("avocados", "avocado")),
    ("sun-dried tomatoes", ("sun-dried tomatoes", "sun-dried tomato")),
])
def test_singular_and_plural(name, expected):
    assert variants(name) == expected


@pytest.mark.parametrize("singular, plural", [
    ("tomato", "tomatoes"),
    ("potato", "potatoes"),
    ("leaf", "leaves"),
    ("bay leaf", "bay leaves"),
    ("loaf", "loaves"),
    ("half", "halves"),
    ("mango", "mangoes"),
])
def test_the_irregular_table_both_ways(singular, plural):
    assert plural in variants(singular)
    assert singular in variants(plural)
    assert "tomatos" not in variants("tomato") and "tomatoe" not in variants("tomatoes")


@pytest.mark.parametrize("name, expected", [
    ("berries", "berry"),
    ("cookies", "cookie"),
    ("chillies", "chilli"),
    ("anchovies", "anchovy"),
])
def test_ies_plurals_reach_their_singular(name, expected):
    assert expected in variants(name)


def test_chilli_reaches_both_plurals():
    assert {"chillis", "chillies"} <= set(variants("chilli"))


@pytest.mark.parametrize("name", [
    "fish", "rice", "hummus", "couscous", "asparagus", "molasses", "flour",
    "olive oil", "garlic", "salmon", "swiss",
])
def test_mass_nouns_are_left_alone(name):
    assert variants(name) == (name,)


@pytest.mark.parametrize("plural, wider", [
    ("peppers", "pepper"),   # black pepper
    ("olives", "olive"),     # olive oil
    ("greens", "green"),     # green beans, green chilli
    ("beans", "bean"),       # vanilla bean
])
def test_a_plural_is_never_reduced_to_a_wider_singular(plural, wider):
    assert variants(plural) == (plural,)
    # The singular input still reaches its plural.
    assert plural in variants(wider)


def test_a_qualified_plural_is_reduced():
    assert variants("bell peppers") == ("bell peppers", "bell pepper")
    assert variants("black beans") == ("black beans", "black bean")


@pytest.mark.parametrize("name", ["", "   ", None])
def test_nothing_in_nothing_out(name):
    assert variants(name) == ()


def test_a_name_with_digits_or_hyphens_in_the_last_word_is_left_alone():
    assert variants("7-up") == ("7-up",)


def test_only_the_last_word_ever_changes():
    for name in ("red lentil", "cherry tomatoes", "bay leaves", "chicken thigh"):
        head = name.rsplit(" ", 1)[0]
        assert all(form.startswith(head + " ") for form in variants(name))


def test_the_tables_are_consistent():
    assert not set(IRREGULAR_PLURALS) & UNINFLECTED
    assert all(word.endswith("s") and " " not in word for word in NO_SINGULAR)


# ------------------------------------------------------------ the clause --

def test_the_phrase_query_is_a_should_of_one_phrase_per_form():
    assert ingredient_phrase_query("ingredients.name", "lentil") == {"bool": {
        "should": [
            {"match_phrase": {"ingredients.name": "lentil"}},
            {"match_phrase": {"ingredients.name": "lentils"}},
        ],
        "minimum_should_match": 1,
    }}
    # A single form keeps the plain phrase.
    assert ingredient_phrase_query("ingredients.name", "rice") == {
        "match_phrase": {"ingredients.name": "rice"}
    }


def test_nested_clause_shape():
    clause = search._ingredient_clause("lentil", nested=True)
    assert clause == {"nested": {"path": "ingredients", "query": {"bool": {
        "should": [
            {"match_phrase": {"ingredients.name": "lentil"}},
            {"match_phrase": {"ingredients.name": "lentils"}},
        ],
        "minimum_should_match": 1,
    }}}}


def test_flat_clause_shape():
    clause = search._ingredient_clause("lentils", nested=False)
    assert clause == {"bool": {"should": [
        {"match_phrase": {"ingredients": "lentils"}},
        {"match_phrase": {"ingredients": "lentil"}},
    ], "minimum_should_match": 1}}


def test_boosted_clauses_carry_the_boost():
    nested = search._ingredient_clause("lentil", nested=True, boost=2.0)
    assert nested["nested"]["boost"] == 2.0 and nested["nested"]["score_mode"] == "max"
    flat = search._ingredient_clause("lentil", nested=False, boost=2.0)
    assert flat["bool"]["boost"] == 2.0
    single = search._ingredient_clause("rice", nested=False, boost=2.0)
    assert single == {"match_phrase": {"ingredients": {"query": "rice", "boost": 2.0}}}


# ---------------------------------------------------- through the builder --

@pytest.fixture(params=[True, False], ids=["nested", "flat"])
def nested(request, monkeypatch):
    monkeypatch.setattr(search, "_ingredients_is_nested", lambda index: request.param)
    return request.param


def test_the_lentil_soup_reading_requires_lentil_or_lentils(nested):
    # The reading prod gave "warming lentil soup without dairy ..." (after #28).
    body = search.build_es_query(search.RecipeSearchConstraints(
        include_ingredients=["lentil"], dish_types=["soup"], moods=["warming"],
        diet_tags=["dairy_free"], max_duration_minutes=40,
    ))
    filters = body["query"]["bool"]["filter"]
    required = [c for c in filters if _phrases(c) & {"lentil", "lentils"}]
    assert len(required) == 1 and _phrases(required[0]) == {"lentil", "lentils"}
    assert ("nested" in required[0]) is nested


@pytest.mark.parametrize("excluded", ["mushroom", "mushrooms", "Mushrooms"])
def test_no_mushrooms_excludes_both_forms(nested, excluded):
    body = search.build_es_query(search.RecipeSearchConstraints(exclude_ingredients=[excluded]))
    must_not = body["query"]["bool"]["must_not"]
    assert any(_phrases(c) == {"mushroom", "mushrooms"} for c in must_not)


def test_an_excluded_peppers_never_excludes_black_pepper(nested):
    body = search.build_es_query(search.RecipeSearchConstraints(exclude_ingredients=["peppers"]))
    excluded = set().union(*(_phrases(c) for c in body["query"]["bool"]["must_not"]))
    assert "peppers" in excluded and "pepper" not in excluded


def test_preferred_ingredients_boost_in_the_index_shape(monkeypatch):
    # The flat `ingredients` field does not exist on the nested catalog index,
    # so the old boost scored nothing there.
    monkeypatch.setattr(search, "_ingredients_is_nested", lambda index: True)
    body = search.build_es_query(search.RecipeSearchConstraints(boost_ingredients=["lentils"]))
    should = body["query"]["bool"]["should"]
    boost = next(c for c in should if "nested" in c)
    assert boost["nested"]["path"] == "ingredients" and boost["nested"]["boost"] == 2.0
    assert _phrases(boost) == {"lentils", "lentil"}
    assert body["query"]["bool"]["minimum_should_match"] == 0   # a boost never filters
    assert not any("match_phrase" in c and "ingredients" in c["match_phrase"] for c in should)


# ------------------------------------------------- FoodChat and agent tools --

class _Req:
    class _Profile:
        allergies: list[str] = []
        diet: list[str] = []

    class _Constraints:
        def __init__(self, include=(), exclude=()):
            self.include_ingredients = list(include)
            self.exclude_ingredients = list(exclude)
            self.exclude_recipe_ids = []
            self.favorite_recipe_ids = []
            self.nutrition_profile = None
            self.cuisines = self.moods = self.flavor_profiles = self.food_groups = []
            self.max_duration_minutes = None

    def __init__(self, include=(), exclude=()):
        self.user_profile = self._Profile()
        self.constraints = self._Constraints(include, exclude)


def test_foodchat_excludes_both_forms():
    filters = foodchat._hard_filters(_Req(exclude=["mushrooms"]), [])
    assert any(_phrases(f) == {"mushrooms", "mushroom"} for f in filters)


def test_foodchat_boosts_both_forms():
    (clause,) = foodchat._include_ingredient_clauses(_Req(include=["lentil"]))
    assert _phrases(clause) == {"lentil", "lentils"} and clause["nested"]["score_mode"] == "max"


def _plan_filters(**kw) -> list[dict]:
    payload = MealPlanRequest(slots=[MealSlotRequest(slot="dinner")], **kw)
    accepted, _ = _validate_options(payload)
    return _filters(payload, accepted, ("main-dish",), dropped=set())


def test_agent_tools_require_either_form():
    filters = _plan_filters(include_ingredients=["lentil"])
    assert any(_phrases(f) == {"lentil", "lentils"} for f in filters)


def test_agent_tools_exclude_either_form_but_not_black_pepper():
    blob = json.dumps(_plan_filters(exclude_ingredients=["mushroom"]))
    assert '"mushrooms"' in blob and '"mushroom"' in blob
    excluded = set().union(*(_phrases(f) for f in _plan_filters(exclude_ingredients=["peppers"])))
    assert "peppers" in excluded and "pepper" not in excluded


# ------------------------------------------------------------------ syntax --

def test_the_changed_code_parses_as_python_3_10():
    root = Path(__file__).resolve().parents[1] / "src" / "recipe_wrangler"
    for relative in ("utils/ingredient_variants.py", "tools/es_recipe_search.py",
                     "catalog/foodchat.py", "api/routers/tools.py"):
        ast.parse((root / relative).read_text(encoding="utf-8"), feature_version=(3, 10))
