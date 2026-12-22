import pytest

from recipe_wrangler.services.adaptation import simulate as S
from recipe_wrangler.services.adaptation import stored_swaps

LINES = {
    0: dict(position=0, text='300g prawns', name='prawns', label='Prawns, raw', weight_g=300.0, cf=20.0, role='shellfish'),
    1: dict(position=1, text='100g pasta', name='pasta', label='Pasta, dried', weight_g=100.0, cf=1.0, role='pasta'),
    2: dict(position=2, text='water', name='water', label='Water', weight_g=200.0, cf=0.0, role=None),
    3: dict(position=3, text='500g pork', name='pork', label='Pork, raw', weight_g=500.0, cf=10.0, role='red_meat'),
    4: dict(position=4, text='1 chicken breast', name='chicken breast', label='Chicken breast', weight_g=0.0, cf=4.0, role='poultry'),
}
FOODS = {
    'chickpea': dict(candidate_id='chickpea', label='Chick peas, canned', role='legume', values={'energy_kcal': 120}, cf=1.5, dry_pulse=False),
    'apple': dict(candidate_id='apple', label='Apple, raw', role='fruit', values={'energy_kcal': 50}, cf=0.3, dry_pulse=False),
    'cornfed': dict(candidate_id='cornfed', label='Chicken, corn-fed, raw', role='poultry', values={'energy_kcal': 150}, cf=4.5, dry_pulse=False),
    'drychick': dict(candidate_id='drychick', label='Chickpeas, dried', role='legume', values={'energy_kcal': 360}, cf=1.2, dry_pulse=True),
}
for _f in FOODS.values():
    _f['name'] = S.display(_f['label'])


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def evaluate(edits, record):
        seen.append(edits)
        return dict(grade_before='Nutriscore_B', grade_after='Nutriscore_A', score_before=2, score_after=-1,
                    before_per_serving={'energy_kcal': 500}, after_per_serving={'energy_kcal': 450})

    ctx = dict(source='irish', region='IE', title='Prawn pasta', serves=2, release_id='r', evaluate=evaluate, lines=LINES)
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: ctx)
    monkeypatch.setattr(S, 'targets', lambda release_id, source: FOODS)
    monkeypatch.setattr(S, '_model', lambda: None)
    monkeypatch.setattr(S, '_cost', lambda lines, serves, region: (sum(l['weight_g'] for l in lines) / 100, set()))
    shellfish = lambda texts: frozenset({'crustacean_shellfish'} if any('prawn' in t.lower() for t in texts) else ())  # noqa: E731
    monkeypatch.setattr(S.na, '_allergens_in', lambda texts: frozenset({'milk'} if any('chicken' in t.lower() for t in texts) else ()) | shellfish(texts))
    monkeypatch.setattr(S.na, 'user_restriction_problems', lambda texts, allergens=(), diet=None: [f'{t}: not {diet}' for t in texts] if diet else [])
    return seen


def test_swap_removes_line_and_adds_new_food_with_its_own_fvl_flag(calls):
    out = S.simulate('r1', 'IE', [{'position': 0, 'op': 'swap', 'candidate_id': 'chickpea', 'weight_g': None}])
    assert calls[-1] == {0: [(0, None)], 'add': [(300.0, {'energy_kcal': 120}, True)]}  # chickpeas count as legume, prawns did not
    assert out['before']['co2e_kg_per_serving'] == pytest.approx((300 * 20 + 100 * 1 + 500 * 10) / 1000 / 2)
    assert out['after']['co2e_kg_per_serving'] == pytest.approx((300 * 1.5 + 100 * 1 + 500 * 10) / 1000 / 2)


def test_animal_food_never_counts_as_fruit_or_vegetable(calls):
    S.simulate('r1', 'IE', [{'position': 0, 'op': 'swap', 'candidate_id': 'cornfed'}])
    assert calls[-1]['add'][0][2] is False  # 'corn' in the label must not make chicken a vegetable


def test_zero_gram_line_can_be_swapped_or_removed_but_not_scaled(calls):
    S.simulate('r1', 'IE', [{'position': 4, 'op': 'swap', 'candidate_id': 'cornfed', 'weight_g': 150}])
    assert calls[-1] == {4: [], 'add': [(150, {'energy_kcal': 150}, False)]}
    S.simulate('r1', 'IE', [{'position': 4, 'op': 'remove'}])
    assert calls[-1] == {4: []}
    with pytest.raises(S.SimulationError, match='bad_weight'):
        S.simulate('r1', 'IE', [{'position': 4, 'op': 'grams', 'weight_g': 100}])


def test_grams_and_remove_scale_the_same_food(calls):
    S.simulate('r1', 'IE', [{'position': 0, 'op': 'grams', 'weight_g': 150}, {'position': 1, 'op': 'remove'}])
    assert calls[-1] == {0: [(150, None)], 1: [(0, None)]}


def test_role_mismatch_and_bad_input_are_rejected(calls):
    with pytest.raises(S.SimulationError, match='bad_candidate'):
        S.simulate('r1', 'IE', [{'position': 0, 'op': 'swap', 'candidate_id': 'apple'}])
    with pytest.raises(S.SimulationError, match='bad_candidate'):  # water has no role, so nothing may replace it
        S.simulate('r1', 'IE', [{'position': 2, 'op': 'swap', 'candidate_id': 'chickpea'}])
    with pytest.raises(S.SimulationError, match='bad_weight'):
        S.simulate('r1', 'IE', [{'position': 0, 'op': 'grams'}])
    with pytest.raises(S.SimulationError, match='bad_position'):
        S.simulate('r1', 'IE', [{'position': 9, 'op': 'remove'}])


def test_cost_is_a_verdict_without_numbers(calls, monkeypatch):
    out = S.simulate('r1', 'IE', [{'position': 0, 'op': 'grams', 'weight_g': 100}])  # fake price: EUR 1 per 100 g, 2 servings
    assert out['cost'] == {'change': 'cheaper', 'message': S.COST_MESSAGE['less']}
    assert 'cost_eur_per_serving' not in out['after']
    monkeypatch.setattr(S, '_cost', lambda lines, serves, region: (1.0, {0}))
    assert S.simulate('r1', 'IE', [{'position': 0, 'op': 'grams', 'weight_g': 100}])['cost'] is None  # an unpriced edited line says nothing


def test_cheaper_message_names_a_cheaper_ingredient_only_for_a_swap(calls, monkeypatch):
    message = lambda *edits: S.simulate('r1', 'IE', list(edits))['cost']['message']  # noqa: E731
    swap = {'position': 0, 'op': 'swap', 'candidate_id': 'chickpea', 'weight_g': 100}
    assert 'cheaper ingredient' in message(swap)
    assert 'ingredient' not in message({'position': 0, 'op': 'remove'})
    assert 'ingredient' not in message(swap, {'position': 1, 'op': 'remove'})


def test_main_ingredient_is_the_protein_named_in_the_title_even_when_lighter():
    assert S._main(dict(title='Prawn pasta', lines=LINES)) == 0  # pork is heavier but not in the title
    assert S._main(dict(title='Pasta bake', lines=LINES)) == 3  # no protein in the title: the heaviest one


def test_dried_pulse_is_not_offered_for_a_cooked_food(calls):
    with pytest.raises(S.SimulationError, match='bad_candidate'):
        S.simulate('r1', 'IE', [{'position': 0, 'op': 'swap', 'candidate_id': 'drychick'}])
    assert S.fits(dict(role='legume', label='Lentils, dried', name='red lentils'), FOODS['drychick'])


def test_swap_reports_added_allergens_and_user_problems_without_blocking(calls):
    out = S.simulate('r1', 'IE', [{'position': 0, 'op': 'swap', 'candidate_id': 'cornfed'}], diet='vegan')
    assert out['allergens_added'] == ['milk']  # the fake detector marks chicken as milk; prawns left, so shellfish is not "added"
    assert out['user_restriction_problems'] == ['Chicken, corn-fed, raw: not vegan']
    assert out['after']['nutri_score']


def test_salt_is_a_seasoning_and_gaps_are_filled_or_rejected():
    assert S.line_role('pepper and salt', '') == 'herb_spice'
    assert S.line_role('low-salt stock cube', '') == 'stock'
    assert S.line_role('bay leaf', '') == 'herb_spice'
    assert S.line_role('Porridge oats, unfortified', '') == 'rice_grain'
    base = {'energy_kcal': 100, 'fat_g': 0.3, 'sodium_mg': 50}
    assert S._filled({'candidate_id': 'x', 'label': 'Cod, raw', 'v': base}, 'fish') == {**base, 'sugar_g': 0.0, 'saturated_fat_g': 0.3}
    assert S._filled({'candidate_id': 'x', 'label': 'Bacon, raw', 'v': base}, 'red_meat') is None  # processed meat may hold sugar
    assert S._filled({'candidate_id': 'x', 'label': 'Cheese', 'v': {'energy_kcal': 300, 'sugar_g': 0, 'saturated_fat_g': 20}}, 'cheese') is None


def test_database_label_or_is_one_food():
    assert S.na.one_food('Halloumi Cheese Fried Or Grilled') == 'Halloumi Cheese Fried and Grilled'


@pytest.mark.parametrize('label, name', [
    ("CHEESE, CHEDDAR TYPE, 34% FAT", 'Cheese, cheddar type, 34% fat'),
    ("Cheddar cheese, from cow's milk", "Cheddar cheese, from cow's milk"),
    ('Chicken, Breast, Without Skin, Raw', 'Chicken, breast, without skin'),
    ('Chicken Upper Thigh Without Bone And Skin Raw', 'Chicken upper thigh without bone and skin'),
    ('Milk, semi-skimmed, 1 % fat, unspecified', 'Milk, semi-skimmed, 1 % fat'),
    ('Crustaceans, shrimp, mixed species, raw (may contain additives to retain moisture)', 'Crustaceans, shrimp, mixed species'),
    ('Prawns, king, grilled from raw', 'Prawns, king, grilled from raw'),
    ('Aubergine caviar, prepacked', 'Aubergine caviar'),
    ('Raw', 'Raw')])
def test_display_name_reads_as_a_food_not_a_database_label(label, name):
    assert S.display(label) == name


def test_different_records_stay_apart_and_a_shared_short_name_shows_the_full_label(monkeypatch):
    def rec(cid, label, kcal, collection='irish'):
        return dict(candidate_id=cid, label=label, collection=collection, v=dict(energy_kcal=kcal, sugar_g=0, saturated_fat_g=0.1, sodium_mg=2), cf=1.0)
    pool = [rec('eu', 'Barley, uncooked', 330, 'nutritional_ingredients_eu'), rec('ie1', 'Barley, uncooked', 327), rec('ie2', 'Barley', 35),
            rec('ie3', 'Spinach, raw', 23)]
    monkeypatch.setattr(S.na, 'release_records', lambda release_id: None)
    monkeypatch.setattr(S.sa, '_pool', lambda records, source, factor: [dict(r) for r in pool])
    S.targets.cache_clear()
    foods = S.targets('r', 'irish')
    S.targets.cache_clear()
    assert sorted(foods) == ['ie1', 'ie2', 'ie3']
    assert [foods[c]['name'] for c in ('ie1', 'ie2', 'ie3')] == ['Barley, uncooked', 'Barley', 'Spinach']


def test_database_label_or_blocks_a_vegan_swap():
    parts = [{'candidate_label': 'Lamb, cutlet or leg, raw', 'matched_label': 'Lentils, boiled'}]
    assert 'Lamb, cutlet or leg, raw: not vegan' in S.na.restriction_problems(parts, ['lentils'])


@pytest.mark.parametrize('label,dish', [('CHICKEN TIKKA', True), ('Lasagne, homemade', True), ('OMELETTE, HAM OMELETTE', True),
                                        ('Lasagne pasta, raw', False), ('Risotto rice Avorio dried uncooked', False), ('Curry powder', False),
                                        ('Meat balls pork fried', True), ('Beef bourguignon, homemade', True), ('Bread, homemade', False)])
def test_whole_dishes_are_not_swap_foods(label, dish):
    assert bool(S.DISH.search(label)) is dish


def test_oil_tip_offers_rapeseed_only_for_a_fattier_plain_oil():
    foods = {'r': dict(candidate_id='r', label='Oil, rapeseed', name='Oil, Rapeseed', values={'saturated_fat_g': 6.6})}
    line = dict(role='oil', weight_g=20.0, label='Oil, sunflower')
    assert S.oil_tip(line, 2.2, foods)['candidate_id'] == 'r'
    assert S.oil_tip(line, 1.0, foods) is None  # already leaner than rapeseed
    for label in ('Olive oil', 'Sesame oil', 'Crêpes fried in sunflower oil'):
        assert S.oil_tip(dict(line, label=label), 3.0, foods) is None


def test_food_list_shows_our_swaps_first_then_same_role_then_most_used(monkeypatch):
    pool = {cid: dict(candidate_id=cid, label=label, name=label, role=role, dry_pulse=False) for cid, label, role in (
        ('beef', 'Beef, mince, raw', 'red_meat'), ('pork', 'Pork, diced, raw', 'red_meat'), ('chicken', 'Chicken, raw', 'poultry'),
        ('turkey', 'Turkey, raw', 'poultry'), ('self', 'Beef, stewing', 'red_meat'))}
    line = dict(position=0, text='450g stewing beef', name='beef', label='Beef, stewing', weight_g=450.0, role='red_meat')
    monkeypatch.setattr(S, '_recent_load', lambda *a: dict(release_id='r', source='irish', lines={0: line}))
    monkeypatch.setattr(S, 'targets', lambda *a: pool)
    monkeypatch.setattr(S, 'usage', lambda release_id: {'turkey': 9, 'chicken': 5, 'beef': 1})
    monkeypatch.setattr(S, '_recent_swaps', lambda *a: [('450g stewing beef', None, ['chicken', 'CHICKEN, RAW'], 'greener'),
                                                       ('another line', 'turkey', [], 'healthier')])
    out = S.foods('r1', 'IE', 0)['foods']
    assert [(f['candidate_id'], f['suggested']) for f in out] == [('chicken', 'greener'), ('beef', None), ('pork', None), ('turkey', None)]


@pytest.mark.parametrize('saved, ok', [
    (['coriander, ground, cilantro', '2 carrots', 'coriander, fresh, to serve',
      'fresh coriander cilantro and 1 lime, to serve'], True),
    (['1 teaspoon ground coriander cilantro', '3 carrots', 'fresh coriander cilantro and 1 lime, to serve'], False),
    (['2 carrots', 'fresh coriander cilantro and 1 lime, to serve'], False),
])
def test_split_lines_bind_to_their_recipe_line(saved, ok):
    lines = ['1 teaspoon ground coriander cilantro', '2 carrots', 'fresh coriander cilantro and 1 lime, to serve']
    assert S.split_lines_bind(saved, lines) is ok


def bind(edges, lines, saved=None):
    """edges: (position, food); the profile holds the same foods with the saved texts."""
    names = [name for _, name in edges]
    return S.position_bind(names, saved or [''] * len(edges), edges, lines)


def test_position_bind_reads_each_line_at_its_position():
    # the HealthyFoods scrape doubles lines; a saved text may be only a name; headers and notes hold no food
    lines = [(0, '4 bunches spinach'), (1, '1 cup milk'), (2, '1 cup milk'), (3, 'For the dressing'), (4, '175g castor sugar'),
             (5, '**Topping:**'), (6, 'salt and pepper'), (7, 'to serve')]
    edges = [(0, 'spinach'), (1, 'milk'), (4, 'sugar'), (6, 'salt'), (6, 'pepper')]
    assert bind(edges, lines, ['4 bunches spinach', '', 'sugar, castor', '', '']) == [
        '4 bunches spinach', '1 cup milk', '175g castor sugar', 'salt and pepper', 'salt and pepper']


@pytest.mark.parametrize('edges, lines, saved, reason', [
    ([(0, 'milk'), (None, 'egg')], [(0, '1 cup milk'), (1, '1 egg')], None, 'source_position_unclear'),
    ([(0, 'milk'), (5, 'egg')], [(0, '1 cup milk'), (1, '1 cup yoghurt')], None, 'source_position_unclear'),  # past the end, no line names the food
    ([(0, 'milk')], [(0, '1 cup milk'), (0, '2 cups milk')], None, 'source_position_unclear'),  # two texts at one position
    ([(0, 'olive oil'), (1, 'sunflower oil')], [(0, '1 tbsp sunflower oil'), (1, '2 tbsp olive oil')], None, 'source_line_names_another_food'),
    ([(0, 'pumpkin')], [(0, '1 cup kumara')], None, 'source_line_names_another_food'),
    ([(0, 'eggs')], [(0, '4 whole eggs (beaten)')], ['2 eggs, beaten'], 'source_amount_differs_from_profile'),
    ([(0, 'milk')], [(0, '1 cup milk'), (1, '¾ cup quinoa')], None, 'source_line_missing_from_profile'),
    ([(0, 'milk')], [(0, '1 cup milk'), (1, '¹⁄³ cup apple cider')], None, 'source_line_missing_from_profile'),
    ([(0, 'milk')], [(0, '1 cup milk'), (1, 'soy sauce')], None, 'source_line_missing_from_profile'),
    ([(0, 'oil'), (1, 'egg')], [(0, '1 tbsp oil'), (1, '1 egg'), (2, '1 tbsp oil')], None, 'source_line_missing_from_profile'),  # used twice, not doubled
    ([(0, 'chicken'), (1, 'chicken')], [(0, '2 chicken breasts'), (1, '2 chicken breasts')], None, 'food_counted_twice'),  # a doubled scrape line, both kept
])
def test_position_bind_blocks_what_it_cannot_prove(edges, lines, saved, reason):
    with pytest.raises(S.SimulationError) as error:
        bind(edges, lines, saved)
    assert error.value.reason == reason


def test_position_bind_needs_the_same_foods_in_the_profile():
    with pytest.raises(S.SimulationError) as error:
        S.position_bind(['milk'], [''], [(0, 'cream')], [(0, '1 cup cream')])
    assert error.value.reason == 'profile_foods_differ_from_recipe'


@pytest.mark.parametrize('label, role', [
    ('Mince Chicken Raw', 'poultry'), ('Minced garlic', 'allium'), ('Mince, raw', 'red_meat'), ('Beef, mince, raw', 'red_meat'),
])
def test_mince_takes_the_role_of_its_food(label, role):
    assert S.food_role(label) == role


def test_baby_food_is_not_offered():
    assert S.NOT_OFFERED.search('MINCED MEAT AND SPAGHETTI, AVERAGE, INDUSTRIAL BABYFOOD') and S.NOT_OFFERED.search('Baby food, carrot')
    assert not S.NOT_OFFERED.search('Carrots, baby, raw') and not S.NOT_OFFERED.search('Spinach, baby')


def test_position_bind_ignores_scrape_fragments_and_a_doubled_line():
    lines = [(0, '1 cup milk'), (1, '4 medium baked potatoes'), (2, '4 medium baked potatoes'), (3, 'leaves picked'), (4, 'rinsed, sliced'),
             (5, 'board for chopping')]
    assert bind([(0, 'milk'), (1, 'baked potatoes')], lines)[1] == '4 medium baked potatoes'


@pytest.mark.parametrize('extra', ['sofrito sauce', 'water', '1 cup couscous', 'tahini'])
def test_position_bind_still_blocks_a_line_that_may_be_a_food(extra):
    with pytest.raises(S.SimulationError) as error:
        bind([(0, 'milk')], [(0, '1 cup milk'), (1, extra)])
    assert error.value.reason == 'source_line_missing_from_profile'


@pytest.mark.parametrize('line', [
    'Cheese sauce', 'Minty raita', 'Mini chive scones', 'NOODLES', '**Cookie Crust**', 'Basic recipe', 'You’ll need', 'Equipment',
    'Raspberry sauce (for 4 serves)', 'To serve (for 4 serves)', 'Roasted pepper relish (makes 1 ½ cups)',
    '(see Notes for ingredient ideas)', '(we used tamarind)', 'optional)', 'are good)',
    'Nutrition information unavailable for this recipe', '*Check Dijon mustard does not contain garlic or onion in the spice mix.',
    'frying pan or medium saucepan for the beef mixture', 'can opener', 'bamboo skewers (optional)', '**aluminum foil**', 'baking tray and baking paper',
    '12 small wooden skewers', '28cm 40cm baking dish', '25cm-round cutter', '**paper cups (3-ounce)**', '[3/4 Tangy Dressing](https://example.org/tangy)'])
def test_position_bind_ignores_sub_recipe_titles_notes_and_equipment(line):
    assert bind([(0, 'milk')], [(0, '1 cup milk'), (1, line)]) == ['1 cup milk']


@pytest.mark.parametrize('extra', ['chilli flakes', 'cooking spray', 'soy sauce', 'sour cream (optional)', 'lime wedges', 'Lemon wedges', 'Lettuce leaves',
                                   '1 beetroot beets , sliced thinly in a food processor', '1 small mango, diced', '1 cup frozen chopped spinach, thawed and drained'])
def test_position_bind_keeps_blocking_a_food_the_parser_dropped(extra):
    with pytest.raises(S.SimulationError) as error:
        bind([(0, 'milk')], [(0, '1 cup milk'), (1, extra)])
    assert error.value.reason == 'source_line_missing_from_profile'


def test_position_bind_allows_one_line_written_twice_in_two_sections():
    lines = [(0, '1 teaspoon olive oil'), (1, 'For the dressing'), (2, '1 cup milk'), (5, '1 teaspoon olive oil')]
    assert bind([(0, 'olive oil'), (2, 'milk'), (5, 'olive oil')], lines) == ['1 teaspoon olive oil', '1 cup milk', '1 teaspoon olive oil']


def test_position_bind_reads_a_split_line_whose_graph_position_lies_after_the_raw_list():
    # "1 orange 2 quarts water" is one source line, two profile lines; the graph numbers the second one past the end of the source
    assert bind([(0, 'orange'), (1, 'water')], [(0, '1 orange 2 quarts water')]) == ['1 orange 2 quarts water'] * 2
    lines = [(0, '400 g flour'), (1, 'a pinch of ground cinnamon, cloves'), (2, '1 tsp butter')]
    assert bind([(0, 'flour'), (1, 'cinnamon'), (2, 'butter'), (3, 'cloves')], lines)[3] == 'a pinch of ground cinnamon, cloves'


def test_position_bind_takes_the_unused_line_for_a_food_written_twice():
    lines = [(0, '75 g butter'), (1, '50 g sugar'), (2, 'butter, to serve')]
    assert bind([(0, 'butter'), (1, 'sugar'), (5, 'butter')], lines)[2] == 'butter, to serve'


@pytest.mark.parametrize('edges,lines', [
    ([(0, 'milk'), (4, 'butter')], [(0, '1 cup milk'), (1, '50 g butter'), (2, '20 g butter')]),  # two unused butter lines: cannot tell which
    ([(0, 'milk'), (4, 'butter')], [(0, '1 cup milk')]),  # no line holds the food at all
    ([(0, 'milk'), (None, 'butter')], [(0, '1 cup milk'), (1, '50 g butter')])])  # no position at all
def test_position_bind_still_blocks_an_edge_it_cannot_place(edges, lines):
    with pytest.raises(S.SimulationError) as error:
        bind(edges, lines)
    assert error.value.reason == 'source_position_unclear'


def test_position_bind_gives_a_salt_or_pepper_twin_the_line_of_its_neighbour():
    lines = [(0, '8 oz egg noodles'), (1, 'salt and pepper to flavor')]
    names = ['egg noodles', 'salt', 'black pepper']
    assert S.position_bind(names, ['', '', ''], [(0, 'egg noodles'), (1, 'salt')], lines) == [
        '8 oz egg noodles', 'salt and pepper to flavor', 'salt and pepper to flavor']
    with pytest.raises(S.SimulationError) as error:  # the neighbour line does not name pepper: not a split
        S.position_bind(['egg noodles', 'black pepper'], ['', ''], [(0, 'egg noodles')], [(0, '8 oz egg noodles')])
    assert error.value.reason == 'profile_foods_differ_from_recipe'


def test_position_bind_reads_a_food_at_its_own_line_when_the_graph_points_at_the_section_line():
    # the scrape adds one line that holds the whole section; the graph edge of "Dijon mustard" sits on it
    lines = [(0, '1 cup milk'), (1, 'Mustard sauce 2 small cucumbers, finely grated 2 teaspoons Dijon mustard'), (2, 'Mustard sauce'),
             (3, '2 small cucumbers, finely grated'), (4, '2 teaspoons Dijon mustard')]
    assert bind([(0, 'milk'), (1, 'Dijon mustard'), (3, 'cucumbers')], lines)[1:] == ['2 teaspoons Dijon mustard', '2 small cucumbers, finely grated']


def test_position_bind_still_blocks_a_second_use_of_a_food_inside_a_section_line():
    lines = [(0, '1 cup milk'), (1, 'Sauce 1 cup milk 2 tbsp flour'), (2, 'Sauce'), (3, '1 cup milk'), (4, '2 tbsp flour')]
    with pytest.raises(S.SimulationError) as error:
        bind([(0, 'milk')], lines)
    assert error.value.reason == 'source_line_missing_from_profile'


def test_position_bind_reads_a_food_at_its_amount_line_when_the_graph_points_at_the_title():
    lines = [(0, '1 cup milk'), (1, 'Couscous'), (2, '1 cup couscous')]
    assert bind([(0, 'milk'), (1, 'couscous')], lines)[1] == '1 cup couscous'
    # two foods on one title, each with its own line
    lines = [(0, '1 cup milk'), (1, 'Tahini yoghurt dressing'), (2, '200g yoghurt'), (3, '½ cup tahini')]
    assert bind([(0, 'milk'), (1, 'yoghurt'), (1, 'tahini')], lines)[1:] == ['200g yoghurt', '½ cup tahini']
    # the food is used earlier too: that line has its own edge
    lines = [(0, '1 mango, diced'), (1, 'Mango sauce'), (2, '½ mango, chopped')]
    assert bind([(0, 'mango'), (1, 'mango')], lines) == ['1 mango, diced', '½ mango, chopped']
    # the edge sits on the joined section line and the title names the food as well
    lines = [(0, 'Rocket pesto 100g rocket leaves 2 tbsp oil'), (1, 'Rocket pesto'), (2, '100g rocket leaves'), (3, '2 tbsp oil')]
    assert bind([(0, 'rocket'), (3, 'oil')], lines) == ['100g rocket leaves', '2 tbsp oil']


@pytest.mark.parametrize('edges, lines', [
    ([(0, 'couscous')], [(0, 'Couscous'), (1, '1 cup couscous'), (2, '2 tbsp couscous')]),  # two amounts, one food saved
    ([(1, 'couscous')], [(0, '1 cup couscous'), (1, 'Couscous')]),  # the amount belongs to an earlier part
    ([(0, 'black pepper')], [(0, 'black pepper'), (1, '1 tsp black pepper')]),  # a food line, not a title
])
def test_position_bind_still_blocks_a_title_it_cannot_resolve(edges, lines):
    with pytest.raises(S.SimulationError) as error:
        bind(edges, lines)
    assert error.value.reason == 'source_line_missing_from_profile'


def test_position_bind_title_does_not_take_the_doubled_copy_of_a_used_line_or_a_note():
    lines = [(0, 'Spiced lentils'), (1, '400g can lentils'), (2, '400g can lentils')]
    assert bind([(0, 'lentils'), (1, 'lentils')], lines) == ['Spiced lentils', '400g can lentils']
    lines = [(0, 'cooking apples – granny smiths are probably the most available'), (1, 'use 1 eating apple to 4 cooking apples, make lots!')]
    with pytest.raises(S.SimulationError):  # seven words or more is a note about the food, not a title
        bind([(0, 'cooking apples')], lines)


def test_position_bind_title_next_to_an_edge_past_the_end_of_the_source():
    lines = [(0, '1 orange 2 quarts water'), (1, 'Couscous'), (2, '1 cup couscous')]
    assert bind([(0, 'orange'), (1, 'couscous'), (3, 'water')], lines) == ['1 orange 2 quarts water', '1 cup couscous', '1 orange 2 quarts water']


@pytest.mark.parametrize('text, role', [
    ('black pepper', 'herb_spice'), ('ground black pepper', 'herb_spice'), ('cracked pepper', 'herb_spice'), ('white pepper', 'herb_spice'),
    ('Pepper, black', 'herb_spice'), ('Black Pepper, Ground', 'herb_spice'), ('Black peppercorns', 'herb_spice'), ('pepper', 'herb_spice'),
    ('Peppers, sweet, red, raw', 'vegetable'), ('red pepper', 'vegetable'), ('Pepper, Hot Chili, Red, Raw', 'vegetable')])
def test_black_pepper_is_a_spice_not_a_vegetable(text, role):
    assert S.food_role(text) == role and S.line_role(text, '') == role


def _options_ctx(monkeypatch, lines):
    def evaluate(edits, record):
        return dict(grade_before='Nutriscore_B', grade_after='Nutriscore_B', score_before=2, score_after=2,
                    before_per_serving={'energy_kcal': 420.12744, 'protein_g': 25.93678, 'sodium_mg': 231.3236},
                    after_per_serving={'energy_kcal': 420.12744, 'protein_g': 25.93678, 'sodium_mg': 231.3236})
    ctx = dict(source='irish', region='IE', title='Pasta', serves=2, release_id='r', evaluate=evaluate, lines=lines, ns={'details': {}}, frying=False)
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: ctx)
    monkeypatch.setattr(S, '_worst_for_health', lambda ctx: (None, None))
    monkeypatch.setattr(S, '_main', lambda ctx: 0)


def test_each_line_names_its_food_and_flags_a_shared_source_text(monkeypatch):
    text = 'Salt and black pepper, to taste'
    _options_ctx(monkeypatch, {
        0: dict(position=0, text='200g pasta', name='pasta', label='Pasta, dried', weight_g=200.0, cf=1.0, role='pasta'),
        1: dict(position=1, text=text, name='salt', label='Salt, table', weight_g=1.0, cf=None, role='herb_spice'),
        2: dict(position=2, text=text, name='black pepper', label='Spices, pepper, black', weight_g=0.5, cf=None, role='herb_spice')})
    items = {i['position']: i for i in S.options('x', 'IE')['ingredients']}
    assert [items[p]['food'] for p in (0, 1, 2)] == ['Pasta', 'Salt', 'Black pepper']
    assert [items[p]['shared_text'] for p in (0, 1, 2)] == [False, True, True]


def test_numbers_are_rounded_only_in_the_answer(monkeypatch):
    _options_ctx(monkeypatch, {0: dict(position=0, text='200g pasta', name='pasta', label='Pasta, dried', weight_g=200.0, cf=1.0, role='pasta')})
    assert S.options('x', 'IE')['baseline']['per_serving'] == {'energy_kcal': 420.1, 'protein_g': 25.9, 'sodium_mg': 231}


@pytest.mark.parametrize('reason, code, words', [
    ('bad_position:7', 'bad_position', 'not in the recipe'), ('bad_candidate:2', 'bad_candidate', 'cannot replace'),
    ('bad_weight:1', 'bad_weight', 'grams'), ('bad_edit:empty_recipe', 'bad_edit', 'at least one'),
    ('no_active_profile', 'no_active_profile', 'no nutrition profile'), ('source_position_unclear', 'source_position_unclear', 'recalculated')])
def test_every_refusal_has_a_stable_code_and_a_message_for_the_user(reason, code, words):
    detail = S.SimulationError(reason).detail()
    assert detail['code'] == code and words in detail['message'].lower() and detail['reason'] == reason


def test_route_answers_the_refusal_as_code_and_message():
    from fastapi import HTTPException
    from recipe_wrangler.services.adaptation.router import _simulation

    def refuse():
        raise S.SimulationError('source_position_unclear')
    with pytest.raises(HTTPException) as error:
        _simulation(refuse)
    assert error.value.status_code == 404 and error.value.detail['code'] == 'source_position_unclear'


def test_full_recipe_card_from_code_with_edited_lines_new_title_and_the_recipe_time(calls, monkeypatch):
    ctx = S._load('x', 'IE')
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: dict(ctx, title='Pork pasta', steps=['Boil the pasta.', 'Fry the pork.'], duration=20.0))
    card = S.full_recipe('x', 'IE', [dict(position=3, op='swap', candidate_id='cornfed'), dict(position=1, op='grams', weight_g=150),
                                     dict(position=0, op='remove')])
    assert card['title'] == 'Chicken pasta'
    assert card['ingredients'] == ['150g pasta', 'water', '500g chicken, corn-fed', '1 chicken breast']
    assert card['changed_lines'] == [0, 2] and card['steps'] == ['Boil the pasta.', 'Fry the pork.'] and card['steps_rewritten'] is False
    assert card['duration_min'] == 20.0


def test_full_recipe_refuses_the_same_bad_edits(calls, monkeypatch):
    ctx = S._load('x', 'IE')
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: dict(ctx, steps=[], duration=None))
    with pytest.raises(S.SimulationError, match='bad_candidate'):
        S.full_recipe('x', 'IE', [dict(position=0, op='swap', candidate_id='apple')])


def test_full_recipe_route(monkeypatch):
    from fastapi.testclient import TestClient
    from recipe_wrangler.api.main import app
    seen = []
    monkeypatch.setattr(S, 'full_recipe', lambda recipe_id, region, edits: seen.append((recipe_id, region, edits)) or dict(title='t'))
    answer = TestClient(app).post('/api/v1/recipes/abc/simulate/recipe', json={'region': 'IE', 'edits': [{'position': 1, 'op': 'remove'}]})
    assert answer.status_code == 200 and answer.json() == {'title': 't'}
    assert seen == [('abc', 'IE', [{'position': 1, 'op': 'remove', 'candidate_id': None, 'weight_g': None}])]


def test_full_recipe_shows_a_line_with_two_foods_once(monkeypatch):
    text = 'Salt and black pepper, to taste'
    lines = {0: dict(position=0, text='200g pasta', name='pasta', label='Pasta', weight_g=200.0, cf=1.0, role='pasta'),
             1: dict(position=1, text=text, name='salt', label='Salt', weight_g=1.0, cf=None, role='herb_spice'),
             2: dict(position=2, text=text, name='black pepper', label='Pepper, black', weight_g=0.5, cf=None, role='herb_spice')}
    ctx = dict(source='irish', region='IE', title='Pasta', serves=2, release_id='r', lines=lines, steps=[], duration=None)
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: ctx)
    monkeypatch.setattr(S, 'targets', lambda release_id, source: {})
    monkeypatch.setattr(S, '_model', lambda: None)
    assert S.full_recipe('x', 'IE', [dict(position=0, op='grams', weight_g=100)])['ingredients'] == ['100g pasta', text]


@pytest.mark.parametrize('edit, shown', [
    (dict(position=1, op='remove'), ['200g pasta', 'Black pepper']),
    (dict(position=1, op='grams', weight_g=0.5), ['200g pasta', '0.5g salt', 'Black pepper']),
    (dict(position=0, op='grams', weight_g=100.333), ['100.3g pasta', 'Salt and black pepper, to taste'])])
def test_editing_one_food_of_a_shared_line_names_the_other_food_alone(monkeypatch, edit, shown):
    text = 'Salt and black pepper, to taste'
    lines = {0: dict(position=0, text='200g pasta', name='pasta', label='Pasta', weight_g=200.0, cf=1.0, role='pasta'),
             1: dict(position=1, text=text, name='salt', label='Salt', weight_g=1.0, cf=None, role='herb_spice'),
             2: dict(position=2, text=text, name='black pepper', label='Pepper, black', weight_g=0.5, cf=None, role='herb_spice')}
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: dict(source='irish', region='IE', title='Pasta', serves=2, release_id='r',
                                                                   lines=lines, steps=[], duration=None))
    monkeypatch.setattr(S, 'targets', lambda release_id, source: {})
    monkeypatch.setattr(S, '_model', lambda: None)
    assert S.full_recipe('x', 'IE', [edit])['ingredients'] == shown


STEPS = ['Cook the pasta for 10 minutes.', 'Fry the pork in the oil for 5 minutes.', 'Season with salt and pepper and serve.']


def _card(monkeypatch, model, lines=None):
    lines = lines or {
        0: dict(position=0, text='200g pasta', name='pasta', label='Pasta', weight_g=200.0, cf=1.0, role='pasta'),
        1: dict(position=1, text='500g pork', name='pork', label='Pork, raw', weight_g=500.0, cf=10.0, role='red_meat'),
        2: dict(position=2, text='1 tbsp oil', name='oil', label='Oil', weight_g=14.0, cf=3.0, role='oil'),
        3: dict(position=3, text='Salt and pepper', name='salt', label='Salt', weight_g=1.0, cf=None, role='herb_spice'),
        4: dict(position=4, text='Salt and pepper', name='black pepper', label='Pepper, black', weight_g=0.5, cf=None, role='herb_spice')}
    ctx = dict(source='irish', region='IE', title='Pork pasta', serves=2, release_id='r', lines=lines, steps=STEPS, duration=20.0)
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: ctx)
    monkeypatch.setattr(S, 'targets', lambda release_id, source: FOODS)
    monkeypatch.setattr(S, '_model', lambda: model)
    S._STEP_CACHE.clear()


def _answer(*steps):
    import json
    return json.dumps({'instructions': [{'source_steps': [i], 'text': t} for i, t in enumerate(steps, 1)]})


class FakeModel:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, messages, schema_name, max_tokens):
        self.calls.append(messages)
        return self.answers.pop(0)


SWAP = [dict(position=1, op='swap', candidate_id='cornfed')]


def test_steps_are_rewritten_live_for_a_swap(monkeypatch):
    model = FakeModel(_answer('Fry the chicken in the oil for 5 minutes.'))
    _card(monkeypatch, model)
    card = S.full_recipe('x', 'IE', SWAP)
    assert card['steps'][1] == 'Fry the chicken in the oil for 5 minutes.' and card['steps_rewritten'] is True and card['steps_reason'] is None
    assert len(model.calls) == 1


def test_model_off_keeps_the_original_steps(monkeypatch):
    _card(monkeypatch, None)
    card = S.full_recipe('x', 'IE', SWAP)
    assert card['steps'] == STEPS and card['steps_rewritten'] is False and card['steps_reason'] == 'model_off'


@pytest.mark.parametrize('bad', [
    ('Fry the chicken in the oil for 12 minutes.',),                           # changed time
    ('Fry the pork in the oil for 5 minutes.',),                               # old food still there
    ('Gently fry the chicken in olive oil for 5 minutes.',),                   # unrelated rewording
    ('Fry the chicken in the oil for 5 minutes.', 'Serve the chicken.')])      # a step too many
def test_a_bad_rewrite_gets_one_retry_then_the_original_steps(monkeypatch, bad):
    model = FakeModel(_answer(*bad), _answer(*bad))
    _card(monkeypatch, model)
    card = S.full_recipe('x', 'IE', SWAP)
    assert card['steps'] == STEPS and card['steps_rewritten'] is False and card['steps_reason'] == 'rewrite_rejected' and len(model.calls) == 2


def test_removing_salt_drops_it_from_the_steps(monkeypatch):
    model = FakeModel(_answer('Season with salt and pepper and serve.'), _answer('Season with pepper and serve.'))
    _card(monkeypatch, model)
    card = S.full_recipe('x', 'IE', [dict(position=3, op='remove')])
    assert card['steps'][2] == 'Season with pepper and serve.' and card['steps_rewritten'] is True and len(model.calls) == 2


def test_no_model_call_when_the_steps_need_no_change(monkeypatch):
    model = FakeModel()
    _card(monkeypatch, model)
    card = S.full_recipe('x', 'IE', [dict(position=0, op='grams', weight_g=150)])
    assert card['steps'] == STEPS and card['steps_rewritten'] is False and card['steps_reason'] == 'no_change_needed' and not model.calls


def test_the_same_edits_are_paid_once(monkeypatch):
    model = FakeModel(_answer('Fry the chicken in the oil for 5 minutes.'))
    _card(monkeypatch, model)
    S.full_recipe('x', 'IE', SWAP)
    assert S.full_recipe('x', 'IE', SWAP)['steps_rewritten'] is True and len(model.calls) == 1


def test_a_model_error_keeps_the_original_steps(monkeypatch):
    def broke(messages, schema_name, max_tokens):
        raise RuntimeError('provider down')
    _card(monkeypatch, broke)
    card = S.full_recipe('x', 'IE', SWAP)
    assert card['steps'] == STEPS and card['steps_rewritten'] is False and card['steps_reason'] == 'model_unavailable'


def test_the_model_client_is_hosted_only(monkeypatch):
    monkeypatch.setenv('ADAPT_LLM_SOURCE', 'vllm')
    assert S._model() is None
    monkeypatch.setenv('ADAPT_LLM_SOURCE', 'openrouter')
    assert isinstance(S._model(), stored_swaps._Hosted)


SALT_OUT = ['Salt and black pepper', 'salt', None, None]
BEANS = ['100g beans', 'beans', '80g chick pea, canned', 'Chick pea, canned']


@pytest.mark.parametrize('old, new, change, ok', [
    ('Boil the pasta with a pinch of salt.', 'Boil the pasta with a pinch of pepper.', SALT_OUT, False),       # another food in its place
    ('Season with salt and pepper.', 'Season.', SALT_OUT, False),                                              # the kept food is lost
    ('Season with salt and cracked black pepper.', 'Season with black pepper.', SALT_OUT, True),
    ('Add cumin, paprika and salt.', 'Add cumin.', SALT_OUT, False),                                           # another food is lost
    ('Boil for 10 minutes with salt.', 'Boil.', SALT_OUT, False),                                              # a time is lost
    ('Season with a little salt and plenty of black pepper.', 'Season with plenty of black pepper.', SALT_OUT, True),
    ('Grate the cucumber and sprinkle it lightly with salt. Let it sit.', 'Grate the cucumber and let it sit.', SALT_OUT, True),
    ('Mash the onion with the black beans.', 'Mash the onion with the chick peas.', BEANS, True),              # 'black' goes with the beans
    ('Mash the onion with the black beans.', 'Mash the chick peas.', BEANS, False),
    ('Add salt. Do not stir.', 'Stir.', SALT_OUT, False)])
def test_a_rewrite_is_refused_only_for_edits_that_mislead(old, new, change, ok):
    out = S.StepsOut.model_validate({'instructions': [{'source_steps': [1], 'text': new}]})
    assert (S._steps_problems(out, [old], [change], ['black pepper', 'cumin', 'paprika', 'onion']) == []) is ok


def test_a_failed_rewrite_is_tried_again_on_the_next_click(monkeypatch):
    broken = '{"instructions":":[{"}'  # seen from a provider
    model = FakeModel(broken, broken, _answer('Fry the chicken in the oil for 5 minutes.'))
    _card(monkeypatch, model)
    assert S.full_recipe('x', 'IE', SWAP)['steps_reason'] == 'rewrite_rejected'
    assert S.full_recipe('x', 'IE', SWAP)['steps_rewritten'] is True


def test_the_client_skips_the_provider_that_breaks_json(monkeypatch):
    import openai
    sent = {}

    class Fake:
        def __init__(self, **k):
            self.chat = self.completions = self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def create(self, **k):
            sent.update(k)
            raise RuntimeError('stop')
    monkeypatch.setattr(openai, 'OpenAI', Fake)
    monkeypatch.setenv('ADAPT_LLM_SOURCE', 'openrouter')
    monkeypatch.setenv('OPENROUTER_API_KEY', 'test-key')
    with pytest.raises(RuntimeError, match='stop'):
        S._model()([], 'StepsOut', 10)
    assert sent['extra_body']['provider'] == {'ignore': ['cloudflare']}


def test_the_same_record_is_kept_whatever_the_database_order(monkeypatch):
    # two databases both list 'Green beans': another record after a restart would refuse the food a user picked before it
    rows = [dict(candidate_id=i, collection='nutritional_ingredients_eu', label='Green beans', cf=0.8) for i in ('slv:331', 'catalogue:331')]
    monkeypatch.setattr(S.na, 'release_records', lambda release_id: [])
    monkeypatch.setattr(S, '_filled', lambda r, role: {'energy_kcal': 30})
    kept = []
    for order in (rows, rows[::-1]):
        monkeypatch.setattr(S.sa, '_pool', lambda *a, order=order: list(order))
        kept.append(list(S.targets.__wrapped__('r', 'irish')))
    assert kept[0] == kept[1] and len(kept[0]) == 1


def test_the_model_gets_only_the_steps_that_name_the_changed_food(monkeypatch):
    model = FakeModel(_answer('Fry the chicken in the oil for 5 minutes.'))
    _card(monkeypatch, model)
    assert S.full_recipe('x', 'IE', SWAP)['steps'] == [STEPS[0], 'Fry the chicken in the oil for 5 minutes.', STEPS[2]]
    import json
    assert json.loads(model.calls[0][1]['content'])['steps'] == ['1. ' + STEPS[1]]


def test_a_recipe_whose_lines_do_not_match_up_opens_with_a_note(monkeypatch):
    lines = {0: dict(position=0, text='pasta', name='pasta', label='Pasta', weight_g=200.0, cf=1.0, role='pasta')}
    ctx = dict(source='irish', region='IE', title='Pasta', serves=2, release_id='r', lines=lines, frying=False, ns={'details': {}}, unsure='source_position_unclear',
               evaluate=lambda edits, record: dict(grade_before='A', grade_after='A', score_before=0, score_after=0, before_per_serving={}, after_per_serving={}))
    monkeypatch.setattr(S, '_load', lambda recipe_id, region: ctx)
    monkeypatch.setattr(S, '_worst_for_health', lambda ctx: (None, None))
    assert S.options('x', 'IE')['note'] == {'code': 'source_position_unclear', 'message': S.UNSURE}
    ctx['unsure'] = None
    assert S.options('x', 'IE')['note'] is None


def test_a_saved_line_of_another_food_is_not_shown_for_a_food():
    assert S._names('black pepper', '1 tsp ground black pepper') and not S._names('black pepper', '3 cups vegetable stock')


def test_a_database_name_or_a_lost_when_is_refused_in_the_steps():
    def problems(old, new, change):
        out = S.StepsOut.model_validate({'instructions': [{'source_steps': [1], 'text': new}]})
        return S._steps_problems(out, [old], [change], ['rice'])
    beans = ['200g peas', 'peas', '200g beans, edamame, frozen', 'Beans, edamame, frozen']
    assert problems('Cook the peas.', 'Cook the beans, edamame, frozen.', beans)
    assert problems('Cook the peas.', 'Cook the edamame beans.', beans) == []
    assert problems('Add water and salt. When it boils, cover.', 'Add water and cover.', SALT_OUT)


ALMONDS, SUGAR, OIL = ('100g almonds (skin-on)', 'almonds'), ('100g caster sugar', 'caster sugar'), ('1 tbsp olive oil', 'olive oil')


@pytest.mark.parametrize('step, food, grams, others, shown', [
    ('Soak 100g almonds in water.', ALMONDS, '50g', [], 'Soak 50g almonds in water.'),
    ('Soak the 100 g of whole almonds for 100 minutes.', ALMONDS, '50g', [], 'Soak the 50g of whole almonds for 100 minutes.'),
    ('Add the almonds (100g) and stir.', ALMONDS, '50g', [], 'Add the almonds (50g) and stir.'),
    ('Mix 100g almonds with 100g caster sugar.', ALMONDS, '50g', [SUGAR], 'Mix 50g almonds with 100g caster sugar.'),
    ('Mix 100g caster sugar with 100g almonds.', ALMONDS, '50g', [SUGAR], 'Mix 100g caster sugar with 50g almonds.'),
    ('Heat 1 tbsp olive oil, then add 1 tbsp water.', OIL, '7g', [], 'Heat 7g olive oil, then add 1 tbsp water.'),
    ('Heat 1 tbsp sesame oil.', OIL, '7g', [('1 tbsp sesame oil', 'sesame oil')], 'Heat 1 tbsp sesame oil.'),
    ('Chop 1/2 cup of celery and 1/4 cup of onion.', ('1/2 cup celery', 'celery'), '30g', [('1/4 cup onion', 'onion')], 'Chop 30g of celery and ¼ cup of onion.'),
    ('Save 1/2 cup pasta water.', ('2 cups penne pasta', 'penne pasta'), '90g', [], 'Save 1/2 cup pasta water.'),  # half a cup is not 2 cups
    ('Add 1/8 cup oil.', ('8 cups oil', 'oil'), '90g', [], 'Add 1/8 cup oil.'),
    ('Add ½ tsp of the black pepper and the white pepper.', ('½ tsp white pepper', 'white pepper'), '1g', [('1 tsp black pepper', 'black pepper')],
     'Add ½ tsp of the black pepper and the white pepper.'),
    ('Heat 1 tbsp oil.', ('1 tbsp oil, plus 2 tsp', 'oil'), '9g', [], 'Heat 1 tbsp oil.'),  # the new grams cover both amounts
    ('Soak 80g of the almonds.', ALMONDS, '50g', [], 'Soak 80g of the almonds.')])  # a part of the food: not its whole amount
def test_a_changed_amount_is_written_into_the_step_by_code(step, food, grams, others, shown):
    assert S._new_amount(step, *food, grams, others) == shown


GRAMS_LINES = {0: dict(position=0, text='500g pork', name='pork', label='Pork, raw', weight_g=500.0, cf=10.0, role='red_meat'),
               1: dict(position=1, text='14g oil', name='oil', label='Oil', weight_g=14.0, cf=3.0, role='oil')}


def test_a_grams_edit_updates_the_steps_without_a_model_call(monkeypatch):
    model = FakeModel()
    _card(monkeypatch, model, GRAMS_LINES)
    monkeypatch.setitem(S._load('x', 'IE'), 'steps', ['Fry 500g pork in the oil for 5 minutes.'])
    card = S.full_recipe('x', 'IE', [dict(position=0, op='grams', weight_g=250)])
    assert card['steps'] == ['Fry 250g pork in the oil for 5 minutes.'] and not model.calls
    assert card['steps_rewritten'] is True and card['steps_reason'] is None


def test_a_swap_with_new_grams_gets_the_new_amount(monkeypatch):
    model = FakeModel(_answer('Fry 250g chicken in the oil for 5 minutes.'))
    _card(monkeypatch, model, GRAMS_LINES)
    monkeypatch.setitem(S._load('x', 'IE'), 'steps', ['Fry 500g pork in the oil for 5 minutes.'])
    card = S.full_recipe('x', 'IE', [dict(position=0, op='swap', candidate_id='cornfed', weight_g=250)])
    assert card['steps'] == ['Fry 250g chicken in the oil for 5 minutes.'] and card['steps_rewritten'] is True
    assert 'Fry 250g pork' in model.calls[0][1]['content']
