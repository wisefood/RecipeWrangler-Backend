"""The swap to a record that states "cooked" must stay on the same food."""
import pytest

from recipe_wrangler.matching.source_suitability import cooked_variant_keeps_food


@pytest.mark.parametrize("name,label,kept", [
    ("green beans", "Beans, brown, cooked", False),
    ("green beans", "Flageolet bean, green, boiled/cooked in water", False),
    ("eggs", "Egg white, cooked", False),
    ("eggs", "Egg yolk, cooked", False),
    ("buns", "Currant buns, toasted", False),
    ("alfalfa sprouts", "Brussels sprouts, cooked", False),
    ("eggs", "Egg, chicken, boiled", True),
    ("chicken breast", "Chicken breast, grilled", True),
    ("flaked almonds", "Almonds, toasted", True),
    ("new potatoes", "Potato, new, boiled/cooked in water", True),
    ("sweet potatoes", "Sweet potato, cooked", True),
    ("prawns", "Prawns cooked", True),
    ("egg whites", "Egg white, cooked", True),
    ("chicken", "chicken, broiler, breast, meat only, cooked, braised", False),
    ("pork", "Pork, loin, roasted", False),
    ("chicken thighs", "Chicken, thigh, without skin, roasted", True),
])
def test_cooked_variant(name, label, kept):
    assert cooked_variant_keeps_food(name, label) is kept
