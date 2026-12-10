"""A record variant nobody asked for must not win; ordinary words must not block the plain record."""
from unittest.mock import Mock, patch

import pytest

from recipe_wrangler.matching.candidate_gate import CompatibilityGatedCatalogue
from recipe_wrangler.matching.runtime import build_annotator
from recipe_wrangler.tools import nutrition_match as nm


def pick(query, *candidates):
    """Matched name for (label, distance) candidates offered by the EU pool."""
    pool = [{"id": str(i), "document": label, "metadata": {"food_name": label}, "distance": distance}
            for i, (label, distance) in enumerate(candidates)]
    with patch.object(nm, "query_eu_nutrition_candidates", return_value=pool):
        return nm.best_nutrition_match(query, "eu")["matched_name"]


@pytest.mark.parametrize("query, plain, variant", [
    ("heavy whipping cream", "fluid cream, heavy whipping", "fluid cream, light whipping"),
    ("sour cream", "sour cream, cultured", "Sour cream, light"),
    ("sour cream", "sour cream, cultured", "Sour cream, fat free"),
    ("cheddar cheese", "cheddar cheese, sharp, sliced", "american cheddar cheese, imitation"),
])
def test_unasked_variant_loses_even_when_closer(query, plain, variant):
    assert pick(query, (plain, 0.14), (variant, 0.11)) == plain


@pytest.mark.parametrize("query, asked, plain", [
    ("light sour cream", "Sour cream, light", "sour cream, cultured"),
    ("low fat sour cream", "Sour cream, reduced fat", "sour cream, cultured"),
])
def test_asked_variant_still_wins(query, asked, plain):
    assert pick(query, (asked, 0.11), (plain, 0.14)) == asked


def test_variant_is_still_used_when_it_is_the_only_record():
    assert pick("sour cream", ("Sour cream, light", 0.11)) == "Sour cream, light"


def test_dried_does_not_disqualify_the_plain_tree_nut():
    assert pick("pine nuts", ("pine nuts, dried", 0.10), ("cashew nuts, raw", 0.28)) == "pine nuts, dried"


@pytest.mark.parametrize("query, label, allowed", [
    ("sour cream", "sour cream, cultured", True),
    ("buttermilk", "buttermilk, cultured, fluid", True),
    ("milk", "Milk, cultured, low fat", False),
    ("cream", "sour cream, cultured", False),
])
def test_cultured_is_no_extra_style_for_a_food_that_is_always_cultured(query, label, allowed):
    gate = CompatibilityGatedCatalogue(Mock(errors=[]), build_annotator())
    gate.begin_input(query)
    gate._check("test", {"id": "1", "document": label})
    rules = {r["rule_id"] for r in gate.audit[-1]["blocking_rules"]}
    style = rules & {"identity.unsupported_product_style", "product.unsupported_subtype"}
    assert not style if allowed else gate.audit[-1]["blocked"]


def test_light_meat_is_white_meat_not_a_diet_variant():
    assert pick("roasted chicken", ("Chicken, light meat, roasted", 0.11), ("Chicken, legs, roasted", 0.14)) \
        == "Chicken, light meat, roasted"


def test_childrens_product_does_not_win_for_the_plain_food():
    low_fat, childrens = "Fromage frais, virtually fat free, fruit", "Fromage frais, fruit, children's, fortified"
    assert pick("fromage frais", (low_fat, 0.11), (childrens, 0.12)) == low_fat


def test_white_chocolate_only_when_written():
    plain, white = "Chocolate, plain", "CHOCOLATE, WHITE CHOCOLATE"
    assert pick("semisweet chocolate", (white, 0.10), (plain, 0.14)) != white
    assert pick("chocolate", (white, 0.10), (plain, 0.14)) == plain
    assert pick("white chocolate", (plain, 0.10), ("White chocolate", 0.14)) == "White chocolate"


@pytest.mark.parametrize("query, vetoed", [("blanched broccoli", False), ("boiled broccoli", True)])
def test_blanching_alone_does_not_refuse_the_plain_record(query, vetoed):
    gate = CompatibilityGatedCatalogue(Mock(errors=[]), build_annotator())
    gate.begin_input(query)
    gate._check("test", {"id": "1", "document": "Broccoli, raw"})
    gate._check("test", {"id": "2", "document": "Broccoli, steamed" if not vetoed else "Broccoli, fried"})
    assert gate.unstated_fallback("BROCCOLI") is vetoed


@pytest.mark.parametrize("query, plain, variant", [
    ("sausage", "Sausage, pork", "Sausage, meatless"),
    ("sweet potato", "Sweet potato, raw", "Sweet potato leaves, raw"),
    ("lemon", "Lemons, raw", "Lemon peel, raw"),
    ("lemon", "Lemons, raw, without peel", "Lemon peel, raw"),
])
def test_unasked_substitute_or_part_loses_even_when_closer(query, plain, variant):
    assert pick(query, (plain, 0.14), (variant, 0.11)) == plain


@pytest.mark.parametrize("query, asked, plain", [
    ("vegetarian sausage", "Sausage, meatless", "Sausage, pork"),
    ("lemon peel", "Lemon peel, raw", "Lemons, raw"),
])
def test_asked_substitute_or_part_stays(query, asked, plain):
    assert pick(query, (plain, 0.14), (asked, 0.11)) == asked
