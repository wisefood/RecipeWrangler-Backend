import pytest

from recipe_wrangler.services.adaptation import adaptation_row as rows, fallback, nutrients

DOC = {'title': 'Beef stew', 'course_types': ['main-dish'], 'duration': 90, 'cost_category': 'high', 'sust_per_serving': 2.0,
       'nutri_points_ie': 8}
ADAPTED = {'recipe_id': 'r', 'mode': 'sustainability', 'status': 'adapted', 'is_adapted': True, 'swap': {}, 'reason_code': None, 'region': 'IE', 'version': 'v'}


def test_known_cost_is_searched_before_unknown_and_time_and_cost_are_upper_limits(monkeypatch):
    seen = []
    monkeypatch.setattr(fallback, '_with_nutrients', lambda found, region: found)
    monkeypatch.setattr(fallback.es, 'build_es_query', lambda c: {'query': {'bool': {'filter': [], 'must': [], 'must_not': []}}})
    monkeypatch.setattr(fallback, '_search', lambda body: seen.append(list(body['query']['bool']['filter'])) or
                        ([] if len(seen) == 1 else [{'_source': {'recipe_id': 'x', 'title': 'Lentil stew'}}]))
    found = fallback.similar_recipes('r', DOC, 'sustainability', 'IE', same_cost=True, similar_time=True)
    assert found == [{'recipe_id': 'x', 'title': 'Lentil stew'}]
    assert seen[0][1:] == [{'range': {'duration': {'gte': 1, 'lte': 90}}}, {'terms': {'cost_category': ['low', 'medium', 'high']}}]
    assert seen[1][2] == {'bool': {'must_not': {'exists': {'field': 'cost_category'}}}}


@pytest.mark.parametrize('new_price, name, expected', [(2.0, 'tofu', 'same'), (40.0, 'lobster', 'changed'), (0.1, 'beans', 'lower'), (None, 'mystery', 'unknown')])
def test_swap_cost_check(monkeypatch, new_price, name, expected):
    prices = {'beef': 2.0, name: new_price}

    def cost(items, serves, region, calibration=None):
        rows = [{'position': i, 'cost_status': 'costed' if prices[x['name']] else 'unmatched_product'} for i, x in enumerate(items)]
        total = sum(prices[x['name']] or 0 for x in items)
        return {'ingredients': rows, 'recipe_cost_category': 'low' if total < 1 else 'medium' if total < 10 else 'high'}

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
    row = rows.adaptation_row('r', 'sustainability', 'IE', same_cost=True)
    assert (row['status'], row['reason_code'], row['swap'], row['alternatives']) == (
        'no_suggestion', 'changes_cost_category', None, [{'recipe_id': 'x'}])


def test_unknown_swap_cost_keeps_the_swap_and_says_so(monkeypatch):
    _wire(monkeypatch, ADAPTED, 'unknown')
    row = rows.adaptation_row('r', 'sustainability', 'IE', same_cost=True)
    assert (row['status'], row['cost_check']) == ('adapted', 'unknown')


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
    body = client.get(url, params={'region': 'IE', 'same_cost': True, 'similar_time': True}).json()
    assert body['reason_code'] == 'changes_cost_category' and body['alternatives'] == [{'recipe_id': 'x'}]
    assert client.get(url, params={'region': 'IE', 'same_cost': 'maybe'}).status_code == 422


@pytest.mark.parametrize('swap', [[{'addition': 'berries', 'grams_per_serving': 80}], [{'category': 'add_fruit_veg', 'candidate_label': 'Berries'}]])
@pytest.mark.parametrize('grade, code', [('Nutriscore_A', 'already_healthy'), ('Nutriscore_C', 'healthier_alternatives')])
def test_addition_gives_way_to_similar_recipes(monkeypatch, swap, grade, code):
    _wire(monkeypatch, dict(ADAPTED, mode='nutrition', swap=swap, provenance={'grade_before': grade}))
    row = rows.adaptation_row('r', 'nutrition', 'IE')
    assert (row['status'], row['reason_code'], row['swap'], row['alternatives']) == ('no_suggestion', code, None, [{'recipe_id': 'x'}])
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [])
    row = rows.adaptation_row('r', 'nutrition', 'IE')
    assert (row['status'], row['swap']) == ('adapted', swap)
