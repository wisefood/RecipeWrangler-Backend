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
    # a listed kind needs no amount ("USDA style" descriptions)
    ("cheese", "Cheese, mozzarella, low sodium", "mozzarella cheese"),
    ("sugars", "Sugars, brown", "brown sugar"),
    ("beans", "Beans, snap, green, canned, drained solids", "green beans"),
    ("beans", "Beans, great northern, mature seeds, canned", "great northern beans"),
    ("peppers", "Peppers, sweet, red, frozen, chopped", "red bell pepper"),
    ("squash", "Squash, summer, zucchini, includes skin, raw", "zucchini"),
    ("squash", "Squash, winter, butternut, raw", "butternut squash"),
    ("lettuce", "Lettuce, red leaf, raw", "red leaf lettuce"),
    ("lettuce", "Lettuce, cos or romaine, raw", "romaine lettuce"),
    ("cabbage", "Cabbage, red, cooked", "red cabbage"),
    ("wheat flour", "Wheat flour, white, all-purpose, unenriched", "all-purpose flour"),
    ("wheat flour", "Wheat flour, whole-grain", "whole wheat flour"),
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
    ("lettuce", "Lettuce, shredded"),
    ("cabbage", "Cabbage, finely sliced"),
    ("peppers", "Peppers, sweet chilli sauce"),
    ("beans", "Beans, rinsed"),
    ("squash", "Squash, peeled, diced"),
])
def test_leaves_other_lines_alone(name, line):
    assert restore_database_name(name, line) is None


def test_applied_before_weights():
    entries = [{"name": "sauce", "measurement": "1.0 pound", "display": "1 pound", "note": ""}]
    names, _, _ = prepare_entries_for_weights(entries, ["1 pound sauce, fish, ready-to-serve"])
    assert names == ["fish sauce"]


@pytest.mark.parametrize(("name", "line", "expected"), [
    # the part, species or type decides the food
    ("chicken", "Chicken, liver, all classes, cooked, simmered", "chicken liver"),
    ("chicken", "Chicken, broilers or fryers, dark meat, thigh, meat and skin, raw", "chicken thigh"),
    ("beef", "Beef, variety meats and by-products, tripe, raw", "beef tripe"),
    ("beef", "Beef, retail cuts, separable fat, cooked", "beef fat"),
    ("pork", "Pork, fresh, backfat, raw", "pork fat"),
    ("turkey", "Fat, turkey", "turkey fat"),
    ("pork skins", "Snacks, pork skins, plain", None),
    ("turkey", "Turkey, skin from whole, (light and dark), roasted", "turkey skin"),
    ("fish", "Fish, catfish, channel, farmed, raw", "catfish"),
    ("fish", "Fish, roe, mixed species, raw", "fish roe"),
    ("milk", "Milk, nonfat, fluid, with added vitamin A", "skim milk"),
    ("milk", "Milk, dry, nonfat, regular", "skim milk powder"),
    ("whole milk", "Milk, dry, whole, without added vitamin D", "whole milk powder"),
    ("sour cream", "Sour cream, fat free", "fat free sour cream"),
    ("sour cream", "Sour cream, imitation, cultured", "imitation sour cream"),
    ("yogurt", "Yogurt, frozen, flavors other than chocolate, lowfat", "frozen yogurt"),
    ("tea", "Beverages, tea, green, brewed, regular", "green tea"),
    ("tea", "Beverages, tea, herb, brewed", "herbal tea"),
    ("wine", "Alcoholic beverage, wine, dessert, sweet", "dessert wine"),
    ("sweet potato", "Sweet potato leaves, cooked, steamed", "sweet potato leaves"),
    ("bananas", "Babyfood, fruit, bananas with tapioca, junior", "baby food bananas"),
    ("chicken", "500 g chicken, thigh, skinless", "chicken thigh"),
    ("bacon", "Bacon, turkey, microwaved", "turkey bacon"),
])
def test_restores_the_stated_part_or_type(name, line, expected):
    assert restore_database_name(name, line) == expected


@pytest.mark.parametrize(("name", "line"), [
    ("chicken", "1 chicken, cut into 8 pieces"),
    ("chicken", "4 pieces chicken, skin removed"),
    ("chicken", "chicken, breast or thigh"),
    ("beef", "500 g beef, diced"),
    ("beef", "Beef, separable lean and fat"),
    ("pork", "1 kg pork, fat trimmed"),
    ("milk", "1 cup milk, warm"),
    ("fish", "fish, to serve"),
    ("tea", "tea, to serve"),
    ("sour cream", "sour cream, to serve"),
    ("yogurt", "1 cup yogurt, plain"),
    ("basil", "basil leaves, to serve"),
    ("kale", "4 cups kale leaves, roughly chopped"),
])
def test_part_or_type_leaves_recipe_lines_alone(name, line):
    assert restore_database_name(name, line) is None


def test_whole_wheat_stated_later_in_a_database_line_is_kept():
    from recipe_wrangler.tools.parse_recipe_tool import restore_database_name
    assert restore_database_name("tortillas", "Tortillas, ready-to-bake, whole wheat") == "whole wheat tortillas"
    assert restore_database_name("crackers", "crackers, cheese, whole wheat") == "whole wheat crackers"
    assert restore_database_name("flour", "2 cups flour, or whole wheat") is None
