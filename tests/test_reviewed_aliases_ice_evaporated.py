from recipe_wrangler.matching.reviewed_aliases import REVIEWED_SELECTIONS, preferred_name


def test_plain_ice_is_water_not_ice_lolly():
    for name in ('ice', 'ice cubes'):
        for region in ('eu', 'irish', 'hungarian', 'slovenian'):
            assert preferred_name(name, region) == name
        assert REVIEWED_SELECTIONS[name]['food_name'] == 'Water, tap'


def test_non_fat_evaporated_milk_is_the_nonfat_record():
    row = REVIEWED_SELECTIONS['non-fat evaporated milk']
    assert row['eu_food_id'] == 'usda_sr_legacy:01097'
    assert row['public']['usda_sr_legacy:01097']['values']['energy_kcal'] == 78.0


import pytest

from recipe_wrangler.matching.reviewed_aliases import lower_fat_name


@pytest.mark.parametrize('name,original,key', [
    ('cheddar cheese', '1/2 cup grated reduced-fat cheddar cheese', 'lower-fat cheddar'),
    ('cheddar', '1 cup half-fat cheddar', 'lower-fat cheddar half fat'),
    ('cream cheese spread', '150g extra-light cream cheese spread', 'lower-fat cream cheese'),
    ('mozzarella cheese', '5 ounces part-skim mozzarella cheese, shredded', 'lower-fat mozzarella'),
    ('cheese', '1/4 cup cheddar or Monterey Jack cheese (shredded, low-fat)', None),
    ('low-fat ricotta cheese', '1 cup low-fat ricotta cheese, plain yogurt or cream cheese', None),
    ('edam or reduced-fat tasty cheese', '½ cup grated edam or reduced-fat tasty cheese', None),
    ('cream cheese with yoghurt and herbs', '150g lite cream cheese, mixed with yoghurt', None),
    ('sour cream', '1 tablespoon light sour cream', 'lower-fat sour cream'),
    ('sour cream', '1 cup fat-free sour cream', None),
    ('sour cream', '1 cup sour cream', None),
    ('cheddar cheese', '1 cup grated cheddar cheese', None),
    ('cheddar cheese', '1 cup fat-free cheddar', None),
    ('cream cheese', '1 package cream cheese', None),
    ('ricotta cheese', '1 cup reduced-fat ricotta', None),
    ('mayonnaise', '2 tablespoons fat-reduced mayonnaise', 'lower-fat mayonnaise'),
    ('mayonnaise', '¼ cup mayonnaise (regular or light)', 'lower-fat mayonnaise'),
    ('mayonnaise or yogurt', '2 tablespoons light mayonnaise or plain yogurt', 'lower-fat mayonnaise'),
    ('mayonnaise or yogurt', '⅓ cup mayonnaise or low-fat plain yogurt', None),
    ('yogurt or mayonnaise', '¼ cup low-fat plain yogurt or mayonnaise', 'lower-fat yogurt'),
    ('mayonnaise', '1 1/2 tablespoons mayonnaise (nonfat)', None),
    ('mayonnaise', '2 tablespoons mayonnaise', None),
])
def test_lower_fat_cheese_key(name, original, key):
    assert lower_fat_name(name, original) == key
    if key:
        assert REVIEWED_SELECTIONS[key]['eu_food_id']


def test_nonfat_milk_is_the_skimmed_record():
    assert REVIEWED_SELECTIONS['nonfat milk']['eu_food_id'] == 'cofid:12-307'


@pytest.mark.parametrize('name,original,key', [
    ('evaporated milk', '1 cup light evaporated milk, chilled', 'lower-fat evaporated milk'),
    ('evaporated milk', '1 cup light and creamy evaporated milk', 'lower-fat evaporated milk'),
    ('evaporated milk', "375ml can 'light and creamy' evaporated milk", 'lower-fat evaporated milk'),
    ('evaporated milk', '400g can light evaporated milk', 'lower-fat evaporated milk'),
    ('evaporated milk', '1 cup reduced-fat evaporated milk', 'lower-fat evaporated milk'),
    ('evaporated milk', '1 cup evaporated milk', None),
    ('evaporated milk', '1/2 cup non-fat evaporated milk', None),
    ('evaporated milk', '1 can (12 ounces) nonfat evaporated milk (see Notes )', None),
])
def test_lower_fat_evaporated_milk_key(name, original, key):
    assert lower_fat_name(name, original) == key
    if key:
        assert REVIEWED_SELECTIONS[key]['eu_food_id'] == 'efsa_portugal:35'
        assert REVIEWED_SELECTIONS[key]['food_name'] == 'Milk, evaporated'


def test_hungarian_pumpkin_uses_the_raw_record():
    from recipe_wrangler.matching.reviewed_aliases import preferred_name
    assert preferred_name('pumpkin', 'hungarian') == 'hungarian raw pumpkin'
    assert preferred_name('pumpkin', 'eu') is None
    assert preferred_name('cooked pumpkin', 'hungarian') is None
    assert REVIEWED_SELECTIONS['hungarian raw pumpkin']['eu_food_id'] == 'ciqual:20044'
