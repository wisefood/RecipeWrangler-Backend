import pytest

from recipe_wrangler.tools import parse_recipe_tool as parser


@pytest.mark.parametrize("name,line,expected", [
    ("butter", "1 tablespoon butter, without salt", "unsalted butter"),
    ("peanut butter", "1 cup peanut butter, smooth style, without salt", "unsalted peanut butter"),
    ("butter", "100g unsalted butter", "unsalted butter"),
    ("tomatoes", "1 can tomatoes, no salt added", "unsalted tomatoes"),
    ("milk", "3 tablespoon milk, fluid, 1% fat, without added vitamin a and vitamin d", "1% milk"),
    ("cream cheese", "100g cream cheese, 3.5% milkfat", "3.5% cream cheese"),
])
def test_restores_stated_salt_and_fat(name, line, expected):
    assert parser.restore_stated_salt_and_fat(name, line) == expected


@pytest.mark.parametrize("name,line", [
    ("unsalted butter", "1 tablespoon butter, without salt"),  # already kept
    ("1% milk", "1 cup milk, 1% fat"),  # already kept
    ("rice", "2 cup rice, white, long-grain, cooked without salt"),  # preparation, not the food
    ("pasta", "200g pasta, boiled in unsalted water"),
    ("butter", "1 tbsp butter (or unsalted margarine)"),  # aside
    ("butter", "1 tbsp butter or low-fat spread"),  # alternative food
    ("butter", "1 tbsp butter, preferably unsalted"),
    ("salt", "1 tsp salt-free seasoning salt"),
    ("beef mince", "500g beef mince, 90% lean"),
    ("sugar", "1 cup sugar to serve with low-fat yogurt"),  # belongs to another food
    ("flour", ""),
    # Fat words are not restored: the matcher rejects most "fat free X" names.
    ("yogurt", "1 cup yogurt, plain, nonfat"),
    ("mozzarella cheese", "1/2 cup fat free mozzarella cheese, shredded"),
    ("milk", "3/4 cup 2% low-fat milk"),
])
def test_leaves_other_names_alone(name, line):
    assert parser.restore_stated_salt_and_fat(name, line) is None


def test_repair_runs_in_the_live_route():
    entries = [{"name": "butter", "measurement": "1 tablespoon", "display": "1 tablespoon", "note": "without salt"}]
    names, _, _ = parser.prepare_entries_for_weights(entries, ["1 tablespoon butter, without salt"])
    assert names == ["unsalted butter"]
