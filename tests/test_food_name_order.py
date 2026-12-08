import pytest

from recipe_wrangler.matching.name_order import natural_food_name


@pytest.mark.parametrize("label,expected", [
    ("Oil, olive, salad or cooking", "olive oil, salad or cooking"),
    ("Salt, table", "table salt"),
    ("Cheese, cheddar", "cheddar cheese"),
    ("Sauce, fish, ready-to-serve", "fish sauce, ready-to-serve"),
    ("Sugars, brown", "brown sugar"),
    ("Beans, kidney, red, raw", "kidney beans, red, raw"),
    ("Nuts, almonds", "almonds"),
    ("Fish, salmon, Atlantic, raw", "salmon, Atlantic, raw"),
    ("Spices, pepper, black", "black pepper"),
    ("Beverages, tea, green, ready-to-drink", "green tea, ready-to-drink"),
    ('Beef, shoulder steak, separable lean and fat, trimmed to 0" fat, choice, cooked, grilled',
     "Beef, shoulder steak, cooked, grilled"),
    ('Beef, round, separable lean only, trimmed to 1/8" fat, all grades, raw', "lean Beef, round, raw"),
    ("Cheese, cheddar (Includes foods for USDA's Food Distribution Program)", "cheddar cheese"),
])
def test_reorders_category_first_names(label, expected):
    assert natural_food_name(label) == expected


@pytest.mark.parametrize("label", [
    "Butter, without salt", "Onions, raw", "Salt", "olive oil", "onion, finely chopped",
    "Cheese, low fat, shredded" , "Beans, canned", "Milk, canned, condensed", "Sauce, ready-to-serve",
])
def test_leaves_other_names_alone(label):
    assert natural_food_name(label) == label


def test_dressing_and_spirit_category_words_are_dropped():
    assert natural_food_name("Salad dressing, mayonnaise, regular") == "mayonnaise, regular"
    assert natural_food_name("Salad dressing, italian dressing, commercial, regular") == "italian dressing, commercial, regular"
    assert natural_food_name("Salad dressing, mayonnaise-type, light") == "Salad dressing, mayonnaise-type, light"
    assert natural_food_name("Alcoholic beverage, distilled, vodka, 80 proof") == "vodka, 80 proof"
    assert natural_food_name("Alcoholic beverage, distilled, all (gin, rum) 80 proof").startswith("Alcoholic beverage")


@pytest.mark.parametrize("name, expected", [
    ("spices, garlic powder", "garlic powder"), ("spices, pepper, black", "black pepper"),
    ("crustaceans, shrimp", "shrimp"), ("nuts, almonds", "almonds"), ("garlic powder", "garlic powder"),
    ("salt and pepper", "salt and pepper"),
])
def test_ingredient_names_reword_like_labels(name, expected):
    assert natural_food_name(name) == expected


def test_sweetener_syrup_is_named_by_its_kind():
    assert natural_food_name("Sweetener, syrup, agave") == "agave syrup"


def test_a_category_that_states_the_product_form_is_kept():
    assert natural_food_name("Snacks, potato sticks") == "Snacks, potato sticks"
    assert natural_food_name("Beverages, carbonated, orange") == "Beverages, carbonated, orange"
