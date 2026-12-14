"""Faults found by the 10 December evaluation samples."""
import pytest

from recipe_wrangler.matching import runtime
from recipe_wrangler.matching.alternatives import select_first_alternative
from recipe_wrangler.matching.occurrence_facts import stated_fat_level
from recipe_wrangler.matching.quantities import (
    adjusted_weight,
    portion_default_estimate,
)
from recipe_wrangler.matching.reviewed_aliases import (
    REVIEWED_SELECTIONS,
    preferred_name,
)
from recipe_wrangler.matching.runtime import _reviewed_values
from recipe_wrangler.matching.source_suitability import recovered_property_support
from recipe_wrangler.tools.nutrition_match import same_food_name
from recipe_wrangler.utils.weigh_calculation_usda_ import _best_portion_for_name


@pytest.mark.parametrize("name,selected", [
    ("mature or extra mature cheddar", "mature cheddar"),
    ("fresh or frozen peas", "fresh peas"),
    ("white or wholemeal bread", "white bread"),
    ("butter or margarine", "butter"),
    ("white or mixed beans", "white"),
    ("plain or milk chocolate", "plain chocolate"),
    ("wholemeal or rye cobb", "wholemeal cobb"),
    ("white or red wine vinegar", "white wine vinegar"),
    ("whole or skim milk", "whole milk"),
])
def test_a_first_branch_that_is_only_a_qualifier_keeps_the_food(name, selected):
    assert select_first_alternative(name).selected == selected


@pytest.mark.parametrize("name,line,grams", [
    ("pistachio nuts", "5 pistachio nuts", 3.0),
    ("pecan halves", "6 pecan halves", 9.0),
    ("cashew nuts", "10 cashew nuts", 16.0),
    ("hazelnuts", "10 hazelnuts", 14.0),
])
def test_counted_nuts_have_a_weight(name, line, grams):
    assert portion_default_estimate(name, line)["weight_g"] == pytest.approx(grams)


def test_a_head_without_a_size_is_not_the_large_one():
    heads = [{"portion_desc": f"head, {size}", "grams_per_unit": g}
             for size, g in [("large", 1248), ("medium", 908), ("small", 714)]]
    assert _best_portion_for_name(heads, "white cabbage")["grams_per_unit"] == 908
    assert _best_portion_for_name(heads, "small white cabbage")["grams_per_unit"] == 714


def test_zero_percent_fat_is_fat_free():
    assert stated_fat_level("yogurt", "500g 0% fat naturally set yogurt") == "fat_free"
    assert stated_fat_level("yogurt", "500g 10% fat yogurt") != "fat_free"


@pytest.mark.parametrize("name,expected", [
    ("cold, cooked chicken", "cooked chicken"),
    ("handfuls mixed salad leaves", "mixed salad leaves"),
    ("chapattis", "chapati"),
    ("rose harissa", "harissa"),
    ("ras-el-hanout spice mix", "ras el hanout"),
    ("pure rosewater", "rose water"),
    ("cold water", "cold water"),
])
def test_unmatched_wording_is_rewritten(name, expected):
    assert same_food_name(name) == expected


@pytest.mark.parametrize("name,line,expected", [
    ("butterbeans", "1 x 400g tin butterbeans, drained", "cooked butter beans"),
    ("lamb", "500g lean diced lamb", "lean diced lamb"),
    ("vegetable stock", "4 cups salt-reduced vegetable stock (made with 4 teaspoons stock powder)", "low sodium stock powder"),
    ("vegetable stock", "2l vegetable stock, made with 3 tsp bouillon powder", "stock powder"),
])
def test_line_wording_selects_a_reviewed_record(name, line, expected):
    assert preferred_name(name, "irish", line) == expected
    assert expected in REVIEWED_SELECTIONS


def test_stock_made_from_powder_weighs_the_powder():
    line = "2l vegetable stock, made with 3 tsp bouillon powder"
    assert adjusted_weight(2000, line, "Stock powder") == 12
    assert adjusted_weight(2000, line, "Broth or stock, prepared") == 2000


def test_a_drained_tin_of_butterbeans_loses_its_liquid():
    assert adjusted_weight(400, "1 x 400g tin butterbeans, drained") == 240


def test_a_public_reviewed_record_survives_the_property_check():
    facts = _reviewed_values({"source": "public:x", "food_name": "Broth", "values": {}})
    recovered_property_support({"facets": {"fat_level": "low"}}, facts)


@pytest.mark.parametrize("name,selected", [
    ("chicken or vegetable stock powder", "chicken stock powder"),
    ("peach or apricot jam", "peach jam"),
    ("rice or bean vermicelli", "rice vermicelli"),
])
def test_a_shared_product_word_stays_with_the_first_option(name, selected):
    assert select_first_alternative(name).selected == selected


def test_an_unusable_regional_record_does_not_replace_a_working_match(monkeypatch):
    working = {"source_facts": {"label": "Icing (sugar)"}, "decision": {"match": {"id": "x"}}, "observed_facts": {}}
    engine = runtime.MatchingEngine.__new__(runtime.MatchingEngine)
    engine.rows = []
    monkeypatch.setattr(engine, "_resolve_any_table", lambda *a: working, raising=False)
    monkeypatch.setattr(engine, "regional_rows", lambda region: [], raising=False)
    monkeypatch.setattr(runtime, "regional_record", lambda *a: {"candidate_id": "y", "candidate": {}, "annotation": {}})
    monkeypatch.setattr(runtime, "calculation_decision", lambda *a, **k: {"kind": "unresolved"})
    assert engine.resolve("icing sugar", "irish", "") is working


@pytest.mark.parametrize("name", ["green beans", "hazelnuts", "cashews", "eggs", "egg noodles", "coconut",
                                  "smoked salmon", "new potatoes", "nonfat greek yogurt"])
def test_common_foods_have_a_reviewed_fallback(name):
    assert name in REVIEWED_SELECTIONS
