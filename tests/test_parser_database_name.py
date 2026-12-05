"""Database-style lines ("category, kind, form"): put back the kind or form the parser dropped."""
import pytest

from recipe_wrangler.tools.parse_recipe_tool import prepare_entries_for_weights, restore_database_name


@pytest.mark.parametrize(("name", "line", "expected"), [
    # kind lost: only the category word is left
    ("sauce", "1 pound sauce, fish, ready-to-serve", "fish sauce"),
    ("oil", "1 tablespoon oil, olive, salad or cooking", "olive oil"),
    ("seeds", "2 tablespoon seeds, sesame seeds, whole, dried", "dried sesame seeds"),
    ("spices", "14 teaspoon spices, thyme, dried", "dried thyme"),
    ("nuts", "12 cup nuts, hazelnuts or filberts", "hazelnuts"),
    ("cheese", "14 cup cheese, parmesan, hard", "hard parmesan cheese"),
    # form lost
    ("ginger", "12 teaspoon spices, ginger, ground", "ground ginger"),
    ("apricots", "100 g apricots, dried, sulfured, uncooked", "dried apricots"),
    ("milk", "14 ounce milk, canned, condensed, sweetened", "sweetened condensed milk"),
    ("bacon", "1/2 cup bacon, meatless", "vegetarian bacon"),
    ("yeast", "1 teaspoon leavening agents, yeast, baker's, active dry", "active dry yeast"),
])
def test_restores_dropped_words(name, line, expected):
    assert restore_database_name(name, line) == expected


@pytest.mark.parametrize(("name", "line"), [
    ("oil", "2 tablespoons oil, for frying"),
    ("oil", "2 tablespoons oil, divided"),
    ("cheese", "1 cup cheese, crumbled"),
    ("milk", "1 cup milk, warm"),
    ("milk", "8 ounces milk, per serving"),
    # lists of several foods, not database descriptions
    ("salt", "Salt, pepper"),
    ("salt", "Salt, black pepper"),
    ("cream", "Cream, milk or yoghurt"),
    ("oil", "Oil, salt and pepper"),
    ("oil", "1 tablespoon oil, butter"),
    ("milk", "100ml milk, water"),
    ("cheese", "Cheese, ham, tomato"),
    ("cheese", "100g cheese, ham, tomato"),
    ("seeds", "2 tbsp seeds, nuts and dried fruit"),
    ("nuts", "Nuts, raisins"),
    # preparation words and branded products on real recipe lines
    ("potatoes", "4 large (300g) potatoes, scrubbed, dried"),
    ("tomato soup", "1 can tomato soup, condensed, low-sodium"),
    ("spaghetti sauce", "1 jar spaghetti sauce, meatless, low-sodium"),
    ("beef", "1 pound beef, ground, 80% lean meat / 20% fat, raw"),  # "ground beef" matches a lean cut
    ("sauce", "1 cup sauce, from the jar"),
    ("milk", "3 tablespoon milk, fluid, 1% fat, without added vitamin a"),
    ("olive oil", "1 tablespoon oil, olive, salad or cooking"),
    ("dried figs", "14 cup figs, dried, uncooked"),
    ("ground cumin", "1 teaspoon cumin, ground"),
    ("onion", "1 onion, ground on a grinder or grated"),
    ("parsley", "2 tablespoons parsley, or 1 teaspoon basil, dried"),
    ("salt", "1 cup apricots, dried, plus salt"),
])
def test_leaves_other_lines_alone(name, line):
    assert restore_database_name(name, line) is None


def test_applied_before_weights():
    entries = [{"name": "sauce", "measurement": "1.0 pound", "display": "1 pound", "note": ""}]
    names, _, _ = prepare_entries_for_weights(entries, ["1 pound sauce, fish, ready-to-serve"])
    assert names == ["fish sauce"]
