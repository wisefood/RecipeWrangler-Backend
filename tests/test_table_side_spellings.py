"""The matcher renames some foods in the ingredient; a table spelling them differently must still be accepted."""
import pytest

from recipe_wrangler.tools import nutrition_match as nm
from recipe_wrangler.utils.food_identity import compare_identities


@pytest.mark.parametrize("query, label", [
    ("cornstarch", "Cornstarch"),
    ("corn starch", "Cornstarch"),
    ("wholemeal flour", "whole-wheat flour"),
    ("kiwi fruit", "Kiwifruit, green, raw"),
])
def test_label_spelling_is_accepted(query, label):
    assert nm._selected_match_level(query, query, label) != "incompatible"


@pytest.mark.parametrize("query, label", [("corn", "Cornstarch"), ("wheat flour", "whole-wheat flour")])
def test_label_spelling_adds_no_new_food(query, label):
    assert nm._selected_match_level(query, query, label) == "incompatible"


@pytest.mark.parametrize("mention, candidate", [("beetroot", "beets"), ("beetroot", "beet"), ("kiwi", "kiwifruit")])
def test_regional_names_are_one_food(mention, candidate):
    assert compare_identities(mention, candidate).relation in {"synonym", "likely_equivalent"}
