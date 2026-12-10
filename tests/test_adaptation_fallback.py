import pytest

from recipe_wrangler.repositories import recipe_adaptations
from recipe_wrangler.services.adaptation import time_swap
from recipe_wrangler.services.adaptation.dish_type import dish_type
from recipe_wrangler.services.adaptation import adaptation_row as rows, fallback, nutrients

DOC = {'title': 'Beef stew', 'course_types': ['main-dish'], 'duration': 90, 'cost_category': 'high', 'sust_per_serving': 2.0,
       'nutri_points_ie': 8}
ADAPTED = {'recipe_id': 'r', 'mode': 'sustainability', 'status': 'adapted', 'is_adapted': True, 'swap': {}, 'reason_code': None, 'region': 'IE', 'version': 'v'}


def test_time_and_cost_options_are_upper_limits(monkeypatch):
    seen = []
    monkeypatch.setattr(fallback, '_with_nutrients', lambda found, region: found)
    monkeypatch.setattr(fallback.es, 'build_es_query', lambda c: {'query': {'bool': {'filter': [], 'must': [], 'must_not': []}}})
    monkeypatch.setattr(fallback, '_search', lambda body: seen.append(list(body['query']['bool']['filter'])) or
                        [{'_source': {'recipe_id': 'x', 'title': 'Lentil stew'}}])
    found = fallback.similar_recipes('r', DOC, 'sustainability', 'IE', cost='same', time='same')
    assert found == [{'recipe_id': 'x', 'title': 'Lentil stew', 'note': None}]
    assert seen[0][1:] == [{'range': {'duration': {'gte': 1, 'lte': 90}}}, {'terms': {'cost_category': ['low', 'medium', 'high']}}]
    fallback.similar_recipes('r', DOC, 'sustainability', 'IE', cost='cheaper')
    assert seen[1][1:] == [{'terms': {'cost_category': ['low', 'medium']}}]


def test_cheaper_lists_nothing_for_a_low_cost_recipe(monkeypatch):
    monkeypatch.setattr(fallback, '_search', lambda body: pytest.fail('no search expected'))
    assert fallback.similar_recipes('r', dict(DOC, cost_category='low'), 'sustainability', 'IE', cost='cheaper') == []


@pytest.mark.parametrize('old_price, new_price, name, expected', [
    (2.0, 2.0, 'tofu', 'same'), (2.0, 40.0, 'lobster', 'changed'), (2.0, 0.1, 'beans', 'lower'), (2.0, None, 'mystery', 'unknown'),
    (5.0, 3.0, 'chicken', 'lower'),  # same category, 1.00 EUR less per serving
    (5.0, 4.96, 'pork', 'same'),  # same category, 0.02 EUR less per serving: not a visible saving
    (5.0, 4.8, 'turkey', 'lower'),  # 0.10 EUR less per serving, only 4% of the recipe
    (5.0, 5.18, 'veal', 'same'),  # 0.09 EUR more per serving: within the allowance
    (5.0, 5.3, 'duck', 'changed'),  # 0.15 EUR more per serving, still the same category
])
def test_swap_cost_check(monkeypatch, old_price, new_price, name, expected):
    prices = {'beef': old_price, name: new_price}

    def cost(items, serves, region, calibration=None):
        rows = [{'position': i, 'cost_status': 'costed' if prices[x['name']] else 'unmatched_product'} for i, x in enumerate(items)]
        total = sum(prices[x['name']] or 0 for x in items)
        return {'ingredients': rows, 'recipe_cost_category': 'low' if total < 1 else 'medium' if total < 10 else 'high',
                'matched_cost_lower_bound_per_serving_eur': total / serves}

    monkeypatch.setattr(fallback, '_profile_lines', lambda *a: ([{'position': 0, 'name': 'beef', 'weight_g': 100}], 2))
    monkeypatch.setattr(fallback, 'load_recipe_cost_calibration', lambda region: None)
    monkeypatch.setattr(fallback, 'calculate_recipe_cost_profile', cost)
    row = {'region': 'IE', 'swap': [{'position': 0, 'candidate_label': name, 'weight_after_g': 100}]}
    assert fallback.swap_cost_check('r', row) == expected
    prices.update({'salt': None, 'LoSalt': None})  # a seasoning swap cannot move the price, priced or not
    monkeypatch.setattr(fallback, '_profile_lines', lambda *a: ([{'position': 0, 'name': 'salt', 'weight_g': 5}], 2))
    assert fallback.swap_cost_check('r', {'region': 'IE', 'swap': [{'position': 0, 'candidate_label': 'LoSalt'}]}) == 'same'
    monkeypatch.setattr(fallback, '_profile_lines', lambda *a: ([{'position': 0, 'name': 'beef', 'weight_g': 100}], 2))
    prices['beef'] = None  # cutting the amount of an unpriced line cannot move the category
    assert fallback.swap_cost_check('r', {'region': 'IE', 'swap': [{'position': 0, 'weight_after_g': 50}]}) == 'same'


def _wire(monkeypatch, row, check='same'):
    monkeypatch.setattr(nutrients, 'row_nutrients', lambda _: {})
    monkeypatch.setattr(recipe_adaptations, 'get_option', lambda *a: None)
    monkeypatch.setattr(rows, '_swap_row', lambda *a: dict(row))
    monkeypatch.setattr(fallback, 'swap_cost_check', lambda *a: check)
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: DOC)
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [{'recipe_id': 'x'}])


def test_swap_that_changes_cost_category_is_replaced_by_alternatives(monkeypatch):
    _wire(monkeypatch, ADAPTED, 'changed')
    assert rows.adaptation_row('r', 'sustainability', 'IE')['status'] == 'adapted'  # option off: not checked
    row = rows.adaptation_row('r', 'sustainability', 'IE', cost='same')
    assert (row['status'], row['reason_code'], row['swap'], row['alternatives']) == (
        'no_suggestion', 'changes_cost_category', None, [{'recipe_id': 'x'}])


@pytest.mark.parametrize('check, status, code', [('lower', 'adapted', None), ('same', 'no_suggestion', 'not_cheaper'),
                                                 ('changed', 'no_suggestion', 'changes_cost_category'), ('unknown', 'no_suggestion', 'cost_unknown')])
def test_cheaper_keeps_only_a_swap_that_lowers_the_cost(monkeypatch, check, status, code):
    _wire(monkeypatch, ADAPTED, check)
    row = rows.adaptation_row('r', 'sustainability', 'IE', cost='cheaper')
    assert (row['status'], row['reason_code'], row['cost_check']) == (status, code, check)


def test_unknown_swap_cost_is_never_offered_under_same_cost(monkeypatch):
    _wire(monkeypatch, ADAPTED, 'unknown')
    row = rows.adaptation_row('r', 'sustainability', 'IE', cost='same')
    assert (row['status'], row['reason_code'], row['swap'], row['cost_check']) == ('no_suggestion', 'cost_unknown', None, 'unknown')


@pytest.mark.parametrize('cost', ['same', 'cheaper'])
@pytest.mark.parametrize('category', ['medium', None])
def test_cost_option_never_lists_recipes_of_unknown_cost(monkeypatch, category, cost):
    queries = []
    monkeypatch.setattr(fallback, '_search', lambda body: queries.append(str(body['query'])) or [])
    doc = {'title': 'Oat muffins', 'sust_per_serving': 1.0, 'cost_category': category}
    assert fallback.similar_recipes('r', doc, 'sustainability', 'IE', cost=cost) == []
    assert len(queries) == (1 if category else 0)
    assert all("'exists': {'field': 'cost_category'}" not in q for q in queries)


def test_no_suggestion_gets_alternatives(monkeypatch):
    _wire(monkeypatch, dict(ADAPTED, status='no_suggestion'))
    assert rows.adaptation_row('r', 'sustainability', 'IE')['alternatives'] == [{'recipe_id': 'x'}]


def test_filler_words_do_not_make_dishes_similar():
    assert fallback.dish_words('Easy Pear and Date Chutney with 2 spices') == 'pear date chutney spices'


def test_only_the_same_kind_of_dish_once_per_title():
    found = fallback._same_dish({'title': 'Egg muffins', 'course_types': []},
                                [{'title': 'Beef stew'}, {'title': 'Oat muffins'}, {'title': 'oat muffins'}])
    assert [c['title'] for c in found] == ['Oat muffins']


@pytest.mark.parametrize('title, kind', [
    ('Turkey Gravy', 'dip_sauce'), ('Cranberry sauce', 'dip_sauce'), ('Salmon in dill sauce', 'main'), ('Chicken with pepper sauce', 'main'),
    ('Steak with tomato sauce', 'main'),
    ('Spaghetti bolognese', 'main'), ('Turkey, rocket and pine nut pasta', 'main'),
    ('Chicken Pasta Salad', 'salad'), ('Pasta minestrone', 'soup'),
    ('Veggie tart', 'main'), ('Sprout and onion tart', 'main'), ('Lemon mousse tart', 'sweet'), ('Orange and honey tart', 'sweet'), ('Gluten-free tart base', 'base'), ('Apple tarte tatin', 'sweet'),
    ('Sweet potato wedges', 'unknown'), ('Sweet cheese dumplings', 'sweet'),
])
def test_kind_of_dish_from_the_title(title, kind):
    assert dish_type(title, []) == kind


@pytest.mark.parametrize('original, candidate, kept', [
    ('Turkey and rocket pasta', 'Tomato spaghetti', True),  # same dish, no shared ingredient
    ('Turkey and rocket pasta', 'Turkey chilli', False),  # one shared ingredient, another dish
    ('Mushroom risotto', 'Mushroom stroganoff', False),
    ('Tomato and basil soup', 'Lentil soup', True),
    ('Turkey and pine nut pasta', 'Pine nut risotto', False),  # 'pine nut' is one ingredient
    ('Ratatouille', 'Oven ratatouille', True),  # no dish word to hold on to
])
def test_a_suggestion_is_the_same_dish_form(original, candidate, kept):
    found = fallback._same_dish({'title': original, 'course_types': ['main-dish']}, [{'title': candidate, 'course_types': ['main-dish']}])
    assert bool(found) is kept


def test_route_passes_the_options(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from recipe_wrangler.services.adaptation.router import router
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    _wire(monkeypatch, ADAPTED, 'changed')
    url = '/api/v1/recipes/r/adaptations'
    body = client.get(url, params={'region': 'IE', 'cost': 'same', 'time': 'same'}).json()
    assert body['reason_code'] == 'changes_cost_category' and body['alternatives'] == [{'recipe_id': 'x'}]
    assert client.get(url, params={'region': 'IE', 'cost': 'maybe'}).status_code == 422


@pytest.mark.parametrize('swap, food, gap', [([{'addition': 'berries', 'grams_per_serving': 80, 'category': 'add_fibre'}], 'berries', 'fibre'),
                                            ([{'category': 'add_fruit_veg', 'candidate_label': 'Berries', 'grams_per_serving': 80}], 'Berries', 'fruit_veg')])
@pytest.mark.parametrize('grade', ['Nutriscore_A', 'Nutriscore_C'])
def test_addition_is_a_serve_with_beside_similar_recipes(monkeypatch, swap, food, gap, grade):
    benefit = {'tip': '+2.1 g fibre per serving; the recipe was low in fibre.', 'notes': ['The dish itself is unchanged.']}
    _wire(monkeypatch, dict(ADAPTED, mode='nutrition', swap=swap, benefit=benefit, provenance={'grade_before': grade}))
    row = rows.adaptation_row('r', 'nutrition', 'IE')
    assert (row['status'], row['reason_code'], row['swap'], row['alternatives']) == ('no_suggestion', 'serve_with', None, [{'recipe_id': 'x'}])
    assert row['serve_with'] == {'food': food, 'grams_per_serving': 80, 'gap': gap,
                                 'explanation': benefit['tip'], 'note': 'The dish itself is unchanged.'}
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [])
    row = rows.adaptation_row('r', 'nutrition', 'IE')
    assert (row['status'], row['swap']) == ('adapted', swap)


def test_note_says_why_the_similar_recipe_is_better():
    doc = {'nutri_score_ie': 'B', 'sust_per_serving': 2.0}
    before = {'saturated_fat_g': 10, 'sugar_g': 20, 'sodium_mg': 500, 'fibre_g': 4}
    alt = {'nutri_score_ie': 'A', 'sust_per_serving': 1.0,
           'nutrients_per_serving': {'saturated_fat_g': 6.5, 'sugar_g': 19, 'sodium_mg': 400, 'fibre_g': 16}}
    assert fallback._note(doc, before, alt, 'ie', 'nutrition') == 'Nutri-Score B to A, about 4 times the fibre, 35% less saturated fat.'
    assert fallback._note(doc, before, alt, 'ie', 'sustainability') == 'Reduces CO2e by 50% per serving (1.00 vs 2.00 kg).'
    assert fallback._note(doc, before, dict(alt, nutri_score_ie='B'), 'ie', 'combined').startswith('Also Nutri-Score B, ')
    assert fallback._note({}, None, {'nutrients_per_serving': {}}, 'ie', 'nutrition') is None


@pytest.mark.parametrize('old, new, expected', [
    ('penne pasta', 'Pasta, dry, wholewheat, raw', 'same'),
    ('plain flour', 'Flour, wheat, wholemeal', 'same'),
    ('yogurt', 'Yogurt Greek skimmed', 'same'),
    ('tortilla', 'Wrap/tortilla wheat wholemeal', 'same'),
    ('pasta', 'Flour, wheat, wholemeal', 'unknown'),  # two different foods still need prices
])
def test_healthier_version_of_the_same_food_needs_no_price(monkeypatch, old, new, expected):
    monkeypatch.setattr(fallback, '_profile_lines', lambda *a: ([{'position': 0, 'name': old, 'weight_g': 100}], 2))
    monkeypatch.setattr(fallback, 'load_recipe_cost_calibration', lambda region: None)
    monkeypatch.setattr(fallback, 'calculate_recipe_cost_profile', lambda items, *a, **k:
                        {'ingredients': [{'cost_status': 'unmatched_product'} for _ in items], 'matched_cost_lower_bound_per_serving_eur': None})
    assert fallback.swap_cost_check('r', {'region': 'IE', 'swap': [{'position': 0, 'candidate_label': new}]}) == expected


def test_cooked_pulses_are_priced_as_the_pulse(monkeypatch):
    priced = []
    monkeypatch.setattr(fallback, '_profile_lines', lambda *a: ([{'position': 0, 'name': 'chicken', 'weight_g': 100}], 2))
    monkeypatch.setattr(fallback, 'load_recipe_cost_calibration', lambda region: None)
    monkeypatch.setattr(fallback, 'calculate_recipe_cost_profile', lambda items, *a, **k: priced.extend(x['name'] for x in items) or
                        {'ingredients': [{'cost_status': 'costed'} for _ in items], 'matched_cost_lower_bound_per_serving_eur': 1.0})
    fallback.swap_cost_check('r', {'region': 'IE', 'swap': [{'position': 0, 'candidate_label': 'cooked lentils'}]})
    assert priced == ['chicken', 'lentils']


def test_price_limit_removes_a_candidate_before_the_route_picks_one():
    from recipe_wrangler.services.adaptation import nutrition_adaptation as na
    values = dict.fromkeys(na.GUARDED, 1.0)
    records = [{'collection': 'nutritional_ingredients_eu', 'label': label, 'candidate_id': label, 'dataset': 'x',
                'v': dict(values, saturated_fat_g=fat), 'f': {'base_identity': 'chicken', 'food_part': 'breast', 'preparation_state': 'raw'}}
               for label, fat in (('Chicken breast a', 0.5), ('Chicken breast b', 1.0), ('Chicken breast c', 2.0))]
    spec = ('chicken', 'breast', None)
    assert na.role_targets(records, spec, 'eu')['label'] == 'Chicken breast b'
    assert na.role_targets(records, spec, 'eu', lambda label: label.endswith('c'))['label'] == 'Chicken breast c'
    assert na.role_targets(records, spec, 'eu', lambda label: False) is None


@pytest.mark.parametrize('name, label, dried', [
    ('Lentils', 'Lentils, green and brown, whole, dried, raw', True),
    ('Beans', 'Beans, butter, dried, boiled in unsalted water', True),
    ('dried chickpeas', 'Chick pea, raw', True),
    ('red lentils', 'Lentils, red, split, dried, raw', False),  # cooks in minutes anyway
    ('butter beans', 'Butter bean or yellow bean, raw', False),  # not said to be dried
    ('1 can beans', 'Beans, dried', False),
    ('string beans', 'String beans, raw', False),
    ('dried oregano', 'Oregano, dried', False),
])
def test_which_lines_are_dried_pulses(name, label, dried):
    assert time_swap.is_dried_pulse(name, label) is dried


def test_dried_lentils_become_tinned():
    change = time_swap.change({'position': 3, 'name': 'Lentils', 'matched_nutritional_ingredient': 'Lentils, green and brown, whole, dried, raw', 'weight_g': 40.0}, '40 g Lentils')
    assert (change['position'], change['candidate_label'], change['weight_after_g']) == (3, 'tinned lentils', 100.0)
    beans = time_swap.change({'position': 0, 'name': 'Beans', 'matched_nutritional_ingredient': 'Beans, butter, dried, boiled in unsalted water', 'weight_g': 50.0}, '50 g Beans')
    assert (beans['candidate_label'], beans['weight_after_g']) == ('tinned butter beans', 50.0)  # already a cooked weight


TINNED = {'status': 'adapted', 'is_adapted': True, 'mode': 'nutrition', 'region': 'IE', 'swap': [{'position': 3, 'category': 'dried_to_tinned'}]}


def test_faster_offers_the_tinned_swap_not_the_goal_swap(monkeypatch):
    _wire(monkeypatch, ADAPTED)
    monkeypatch.setattr(time_swap, 'faster_row', lambda *a: dict(TINNED))
    assert rows.adaptation_row('r', 'nutrition', 'IE', time='faster')['swap'] == TINNED['swap']


def test_faster_without_dried_pulses_lists_quicker_recipes(monkeypatch):
    _wire(monkeypatch, ADAPTED)
    monkeypatch.setattr(time_swap, 'faster_row', lambda *a: None)
    row = rows.adaptation_row('r', 'nutrition', 'IE', time='faster')
    assert (row['status'], row['reason_code'], row['swap'], row['alternatives']) == ('no_suggestion', 'no_faster_swap', None, [{'recipe_id': 'x'}])


@pytest.mark.parametrize('swap, slow', [
    ({'category': 'brown_rice', 'candidate_label': 'Rice, brown, basmati, raw'}, True),
    ({'candidate_label': 'Barley, wholegrain, raw'}, True),
    ({'category': 'canned_chickpeas_to_cooked', 'candidate_label': 'Chick pea, boiled/cooked in water'}, True),
    ({'category': 'wholemeal_pasta', 'candidate_label': 'Pasta, dry, wholewheat, raw'}, False),
    ({'category': 'protein_swap', 'candidate_label': 'chicken'}, False),
])
def test_same_time_drops_a_swap_that_cooks_longer(monkeypatch, swap, slow):
    _wire(monkeypatch, dict(ADAPTED, swap=[swap]))
    row = rows.adaptation_row('r', 'sustainability', 'IE', time='same')
    assert (row['status'], row['reason_code'] == 'takes_longer') == (('no_suggestion', True) if slow else ('adapted', False))
    assert rows.adaptation_row('r', 'sustainability', 'IE')['status'] == 'adapted'


def test_a_stored_option_answer_is_served_without_computing(monkeypatch):
    asked = []
    monkeypatch.setattr(recipe_adaptations, 'get_option', lambda *a: asked.append(a) or {'status': 'stored'})
    monkeypatch.setattr(rows, '_swap_row', lambda *a: pytest.fail('computed'))
    assert rows.adaptation_row('r', 'nutrition', 'ie', cost='cheaper', time='same') == {'status': 'stored'}
    assert asked == [('r', 'nutrition', 'IE', 'cheaper:same')]


SWAP = dict(ADAPTED, swap=[{'candidate_label': 'chicken', 'position': 0}])
FOUND = dict(ADAPTED, swap=[{'candidate_label': 'turkey', 'position': 0}], provenance={})


def test_search_looks_for_another_swap_when_the_stored_one_is_too_dear(monkeypatch):
    _wire(monkeypatch, SWAP)
    monkeypatch.setattr(fallback, 'swap_cost_check', lambda _, row: 'lower' if row['swap'][0]['candidate_label'] == 'turkey' else 'changed')
    monkeypatch.setattr(rows, '_search_swap', lambda *a: dict(FOUND))
    assert rows.compute_adaptation_row('r', 'sustainability', 'IE', cost='cheaper', search=True)['swap'] == FOUND['swap']
    assert rows.compute_adaptation_row('r', 'sustainability', 'IE', cost='cheaper')['status'] == 'no_suggestion'  # no search unless asked


def test_search_never_adds_a_swap_the_default_answer_lacks(monkeypatch):
    _wire(monkeypatch, dict(ADAPTED, status='no_suggestion'), 'changed')
    monkeypatch.setattr(rows, '_search_swap', lambda *a: pytest.fail('searched'))
    assert rows.compute_adaptation_row('r', 'sustainability', 'IE', cost='cheaper', search=True)['status'] == 'no_suggestion'


def test_search_for_same_time_replaces_a_slow_swap(monkeypatch):
    _wire(monkeypatch, dict(ADAPTED, swap=[{'category': 'brown_rice', 'candidate_label': 'brown rice'}]))
    monkeypatch.setattr(rows, '_search_swap', lambda *a: dict(FOUND))
    assert rows.compute_adaptation_row('r', 'sustainability', 'IE', time='same', search=True)['swap'] == FOUND['swap']


@pytest.mark.parametrize('mode', ['sustainability', 'combined'])
def test_tinned_swap_is_only_offered_for_nutrition(monkeypatch, mode):
    _wire(monkeypatch, ADAPTED)
    monkeypatch.setattr(time_swap, 'faster_row', lambda *a: dict(TINNED))
    assert rows.adaptation_row('r', mode, 'IE', time='faster')['reason_code'] == 'no_faster_swap'
