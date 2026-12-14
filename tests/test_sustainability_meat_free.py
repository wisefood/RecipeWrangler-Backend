import pytest

from recipe_wrangler.services.adaptation import sustainability_live as L
from recipe_wrangler.tools import sustainability_factors as F


@pytest.mark.parametrize('name,gb_value', [
    ('vegetarian sausages', 0.796), ('vegan frozen sausages', 0.796), ('vegetarian bacon', 0.324), ('plant-based bacon', 0.324),
    ('vegan chicken pieces', 1.031), ('meat-free chicken', 1.031), ('vegetarian mince', 0.710), ('vegetarian beef alternative', 0.710),
    ('vegan burgers', 0.708), ('vegan mayonnaise', 2.670), ('sriracha vegannaise', 2.670), ('vegan butter', 2.520),
    ('dairy-free butter alternative', 2.520),
])
def test_meat_free_and_vegan_foods_get_the_concito_vegan_value(name, gb_value):
    for cf, source in (F.factor_for(name, 100, 'irish')[:2], L.factor_route(name, 100, 'irish')[:2]):
        assert (round(cf, 3), source) == (gb_value, 'concito')


@pytest.mark.parametrize('name', ['plant-based milk', 'dairy-free milk alternative', 'vegan semi-skimmed milk'])
def test_plant_milk_uses_the_soy_drink_record(name):
    assert F.factor_for(name, 100)[2] == 'soy drink plain prepacked'
    assert L.factor_route(name, 100)[3] == 'soy drink plain prepacked'


@pytest.mark.parametrize('name', ['vegan bolognese sauce', 'vegan custard', 'dairy-free yoghurt'])
def test_without_a_vegan_record_the_food_stays_unscored(name):
    assert F.factor_for(name, 100)[0] is None
    assert L.factor_route(name, 100)[0] is None


@pytest.mark.parametrize('name', ['vegan cheese', 'vegan cheddar', 'dairy-free cheese'])
def test_vegan_cheese_uses_the_plant_based_record(name):
    assert F.factor_for(name, 100)[2].startswith('plant based cheese')
    assert L.factor_route(name, 100)[3].startswith('plant based cheese')


@pytest.mark.parametrize('name,record', [
    ('vegetarian cheese', 'cheddar cheese from cow s milk'), ('vegetarian butter', 'butter 82 fat unsalted'),
    ('vegan margarine', 'vegetable fat margarine type 80 fat unsalted'), ('vegan coconut milk', 'coconut milk or coconut cream'),
    ('vegan peanut butter', 'peanut butter or peanut paste'), ('butter', 'butter 82 fat unsalted'),
    ('low-fat milk or fortified plant-based alternative', 'milk semi skimmed uht'),
])
def test_plant_and_vegetarian_dairy_names_keep_their_record(name, record):
    assert F.factor_for(name, 100)[2] == record


def test_matched_animal_record_does_not_override_a_vegan_name():
    code = next(c for c, (_, rec) in L._codes().items() if 'butter' in rec.lower() and 'peanut' not in rec.lower())
    assert L.factor_route('vegan butter', 100, label='Butter, unsalted', candidate_id=f'ciqual:{code}')[1] == 'concito'


def test_a_line_matched_by_database_code_still_gets_the_other_indicators():
    from recipe_wrangler.tools.sustainability_calculator import sustainability_tool_vector
    code = next(c for c, (_, rec) in L._codes().items() if rec == 'Egg, raw')
    res = sustainability_tool_vector.func(title='t', ingredient_names=['egg'], weights=[100.0], candidate_ids=[f'ciqual:{code}'])
    assert res['indicators']['totals']['land_use_pt'] > 0
