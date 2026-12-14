"""Regressions found reviewing PR #16 (14 Dec): patting dry is not a dried food, preparation words never pull in a frozen
record, and a tin's "about" weight is still drained."""
import pytest

from recipe_wrangler.matching.quantities import adjusted_weight
from recipe_wrangler.matching.stated_label import _closer
from recipe_wrangler.tools.parse_recipe_tool import restore_database_name


@pytest.mark.parametrize("name, line", [
    ("salmon fillets", "4 salmon fillets, skin removed, dried"),
    ("shrimp", "1 lb shrimp, peeled and deveined, dried"),
    ("chickpeas", "1 can chickpeas, rinsed and drained, dried"),
    ("parsley", "1 bunch parsley, stems removed, dried"),
    ("pork chops", "4 pork chops, 1 inch thick, dried"),
])
def test_dried_after_a_preparation_is_patting_dry(name, line):
    assert "dried" not in (restore_database_name(name, line) or name)


def test_dried_right_after_the_food_is_still_its_dried_form():
    assert restore_database_name("apricots", "100 g apricots, dried") == "dried apricots"


@pytest.mark.parametrize("stated, current, passed", [
    ("1 onion, finely chopped", "Onions, raw", ["Onions, raw", "Onions, frozen, chopped, unprepared"]),
    ("cheese, shredded", "Cheese, cheddar", ["Cheese, cheddar", "Cheese, mozzarella, shredded"]),
])
def test_preparation_words_do_not_move_the_pick(stated, current, passed):
    assert _closer(stated, passed, current) is None


@pytest.mark.parametrize("line, weight, expected", [
    ("1 can (about 400 g) chickpeas, drained and rinsed", 400.0, 240.0),
    ("1 tin (about 425 g) kidney beans, drained", 425.0, 255.0),
    ("1 small carrot (about 60 g)", 80.0, 60.0),
])
def test_about_weight_of_a_tin_is_still_drained(line, weight, expected):
    assert adjusted_weight(weight, line) == pytest.approx(expected)
