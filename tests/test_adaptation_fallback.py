import pytest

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
    found = fallback.similar_recipes('r', DOC, 'sustainability', 'IE', cost='same', similar_time=True)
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
    prices['beef'] = None  # cutting the amount of an unpriced line cannot move the category
    assert fallback.swap_cost_check('r', {'region': 'IE', 'swap': [{'position': 0, 'weight_after_g': 50}]}) == 'same'


def _wire(monkeypatch, row, check='same'):
    monkeypatch.setattr(nutrients, 'row_nutrients', lambda _: {})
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


def test_route_passes_the_options(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from recipe_wrangler.services.adaptation.router import router
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    _wire(monkeypatch, ADAPTED, 'changed')
    url = '/api/v1/recipes/r/adaptations'
    body = client.get(url, params={'region': 'IE', 'cost': 'same', 'similar_time': True}).json()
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
