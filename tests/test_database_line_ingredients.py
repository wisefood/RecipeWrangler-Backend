"""Volume weights and name restores for food-database style ingredient lines."""
import pytest

from recipe_wrangler.tools import ingredient_weight_tool as w
from recipe_wrangler.tools.parse_recipe_tool import restore_database_name


def grams(name, unit):
    result = w._reference_weight_fallback(name, "1", w._clean_unit(unit))
    return result and result[0]


@pytest.mark.parametrize("name, unit, expected", [
    ("milk", "gallon", 3899), ("water", "gallons", 3785), ("water", "gal", 3785), ("water", "gals", 3785),
    ("vegetable oil", "cup", 220.8), ("vegetable juice", "cup", 249.6),
    ("mixed vegetables", "cup", 150), ("vegetable stock", "cup", 240),
    ("oil, olive, salad or cooking", "cup", 220.8), ("salad oil", "cup", 220.8), ("mixed salad", "cup", 40),
    ("whipped cream", "cup", 120), ("pressurized whipped cream", "cup", 60),
    ("cream, whipped, cream topping, pressurized", "cup", 60),
    ("heavy whipping cream", "cup", 237.6), ("whipped cream cheese", "tablespoon", None),
    ("ice cream", "cup", 132), ("ice creams, vanilla", "pint", 260.25), ("ice creams", "gallon", 2082),
    ("ice cubes", "cup", 140),
    ("buttermilk", "ml", 1.03), ("lowfat buttermilk", "ml", 1.03),
    ("mayonnaise", "cup", 220), ("mayonnaise", "tablespoon", 13.75), ("pine nuts", "cup", 135), ("pine nuts", "ml", 0.5625),
])
def test_volume_weight(name, unit, expected):
    got = grams(name, unit)
    if expected is None:  # not whipped cream: neither of the new cream weights
        assert got is None or got not in (pytest.approx(7.5), pytest.approx(3.75))
    else:
        assert got == pytest.approx(expected, rel=0.002)


@pytest.mark.parametrize("name, line, expected", [
    ("cream", "1 cup cream, fluid, heavy whipping", "heavy whipping cream"),
    ("cream", "1 cup cream, fluid, light whipping", "light whipping cream"),
    ("cream", "1 cup cream, fluid, light (coffee cream or table cream)", "light cream"),
    ("cream", "1 cup cream, sour, cultured", "sour cream"),
    ("cream", "1 cup cream, sour, reduced fat, cultured", "reduced fat sour cream"),
    ("cream", "1 cup cream, whipped, cream topping, pressurized", "pressurized whipped cream"),
    ("cream", "1 cup cream, whipped", None),  # ordinary recipe: measure, then whip
    ("cream", "Cream, sugar", None),
    ("salad dressing", "1/2 cup salad dressing, mayonnaise, regular", "mayonnaise"),
    ("salad dressing", "1/2 cup salad dressing, mayonnaise, light", "light mayonnaise"),
    ("salad dressing", "1 cup salad dressing, italian dressing, commercial, regular", "italian dressing"),
    ("salad dressing", "1 tbsp salad dressing, ranch dressing, fat-free", "fat-free ranch dressing"),
    ("salad dressing", "1 tbsp salad dressing, for serving", None),
    ("pine nuts", "1 cup nuts, pine nuts, dried", None),
    ("nuts", "1 cup nuts, pine nuts, dried", "pine nuts"),
    ("nuts", "1 cup nuts, coconut meat, dried", "dried coconut meat"),
    ("leavening agents", "1 tablespoon leavening agents, baking soda", "baking soda"),
    ("syrups", "1 cup syrups, corn, light", "corn syrup"),
    ("syrups", "2 teaspoon syrups, sugar free", "sugar free syrup"),
    ("beans", "2 pound beans, snap, green, raw", "snap beans"),
    ("beans", "15 ounce beans, kidney, all types, mature seeds, raw", "kidney beans"),
    ("noodles", "8 ounce noodles, japanese, soba, dry", "soba noodles"),
    ("noodles", "2 cup noodles, egg, dry", "egg noodles"),
    ("dried spices", "1 teaspoon spices, rosemary, dried", "dried rosemary"),
    ("beans", "1 cup beans, rice", None),
    ("noodles", "1 cup noodles, chicken", None),
    ("syrups", "Syrups, corn", None),
    ("sugars", "1 cup sugars, granulated", "granulated sugar"),
    ("sugars", "1/2 cup sugars, brown", "brown sugar"),
    ("sugar", "1 cup sugars, powdered", "powdered sugar"),
    ("sweetener", "1 tablespoon sweetener, syrup, agave", "agave syrup"),
    ("sugar", "1 cup sugar, divided", None),
    ("sweetener", "1 tablespoon sweetener, to taste", None),
])
def test_restore_database_name(name, line, expected):
    assert restore_database_name(name, line) == expected


def test_vegetable_shortening_cup_is_not_zero_or_mixed_vegetables():
    assert grams("vegetable shortening", "cup") == pytest.approx(205, rel=0.03)


def test_bare_cream_whipped_is_measured_before_whipping():
    assert grams("cream, whipped", "cup") == pytest.approx(237.6)
