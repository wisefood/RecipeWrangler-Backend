import pytest

from recipe_wrangler.matching.runtime import build_annotator
from recipe_wrangler.matching.stated_label import label_key, refine

annotate = build_annotator().annotate


def choose(stated, parsed, current, passed):
    found = refine(stated, parsed, current, passed, {}, annotate)
    return found[0] if found else current


@pytest.mark.parametrize("left, right", [
    ("Noodles, egg, cooked", "Noodles, cooked, egg"),
    ("Refried beans, canned (includes USDA commodity)", "Refried beans, canned"),
    ("Beverages, carbonated, club soda", "carbonated, club soda"),
])
def test_same_label(left, right):
    assert label_key(left) == label_key(right)


@pytest.mark.parametrize("left, right", [
    ("Noodles, egg, cooked", "Noodles, egg, dry"),
    ("Beans, with pork", "Pork, with beans"),
])
def test_different_label(left, right):
    assert label_key(left) != label_key(right)


def test_reordered_label_answers_a_refusal():
    assert choose("Noodles, egg, cooked", "egg noodles", None, ["Noodles, cooked, egg"]) == "Noodles, cooked, egg"


def test_stated_part_only_refuses_another_part():
    assert refine("Chicken, broilers or fryers, skin only, raw", "chicken", "Chicken breast", [], {}, annotate) == (None, "source_edible_part")


def test_a_refusal_with_a_named_subtype_does_not_crash():
    assert refine("Cheese, swiss", "cheese", None, [], {}, annotate) is None


def test_stated_words_pick_the_closer_record_under_the_same_heading():
    assert choose("bread, white wheat", "bread", "Bread, wheat", ["Bread, wheat", "Bread, wheat, white wheat"]) == "Bread, wheat, white wheat"


@pytest.mark.parametrize("stated, parsed, current, other", [
    ("tart apple, cored & chopped", "apple", "Apple", "Apple tart"),
    ("sour cream, reduced-fat", "sour cream", "12% sour cream", "Dips, sour-cream based, reduced fat"),
    ("long green chillies, chopped", "chilli", "Chilli, green, raw", "Chilli, Quorn, homemade"),
])
def test_ordinary_recipe_lines_are_not_reranked(stated, parsed, current, other):
    assert choose(stated, parsed, current, [current, other]) == current
