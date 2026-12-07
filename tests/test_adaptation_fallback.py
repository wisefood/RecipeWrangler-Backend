from recipe_wrangler.services.adaptation import adaptation_row as rows, fallback

DOC = {'title': 'Beef stew', 'course_types': ['main-dish'], 'duration': 90, 'cost_category': 'high', 'sust_per_serving': 2.0,
       'nutri_points_ie': 8}
ADAPTED = {'recipe_id': 'r', 'mode': 'sustainability', 'status': 'adapted', 'is_adapted': True, 'swap': {}, 'reason_code': None}


def test_over_limits_ignores_unknown_values():
    assert fallback.over_limits(DOC, 30, 'medium') == ['time', 'cost']
    assert fallback.over_limits(DOC, 120, 'high') == []
    assert fallback.over_limits({}, 30, 'low') == []


def test_known_cost_is_searched_before_unknown(monkeypatch):
    seen = []
    monkeypatch.setattr(fallback.es, 'build_es_query', lambda c: {'query': {'bool': {'filter': [], 'must': [], 'must_not': []}}})
    monkeypatch.setattr(fallback, '_search', lambda body: seen.append(list(body['query']['bool']['filter'])) or
                        ([] if len(seen) == 1 else [{'_source': {'recipe_id': 'x', 'title': 'Lentil stew'}}]))
    assert fallback.similar_recipes('r', DOC, 'sustainability', 'IE', max_cost='medium') == [{'recipe_id': 'x', 'title': 'Lentil stew'}]
    assert seen[0] == [{'range': {'sust_per_serving': {'lte': 1.8}}}, {'terms': {'cost_category': ['low', 'medium']}}]
    assert seen[1][1] == {'bool': {'must_not': {'exists': {'field': 'cost_category'}}}}


def _wire(monkeypatch, row):
    monkeypatch.setattr(rows, '_swap_row', lambda *a: dict(row))
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: DOC)
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [{'recipe_id': 'x'}])


def test_swap_is_kept_within_limits_and_replaced_by_alternatives_over_them(monkeypatch):
    _wire(monkeypatch, ADAPTED)
    assert rows.adaptation_row('r', 'sustainability', 'IE', max_minutes=120)['status'] == 'adapted'
    row = rows.adaptation_row('r', 'sustainability', 'IE', max_minutes=30)
    assert (row['status'], row['reason_code'], row['swap'], row['alternatives']) == (
        'no_suggestion', 'over_user_limits', None, [{'recipe_id': 'x'}])


def test_no_suggestion_gets_alternatives(monkeypatch):
    _wire(monkeypatch, dict(ADAPTED, status='no_suggestion'))
    assert rows.adaptation_row('r', 'sustainability', 'IE')['alternatives'] == [{'recipe_id': 'x'}]


def test_filler_words_do_not_make_dishes_similar():
    assert fallback.dish_words('Easy Pear and Date Chutney with 2 spices') == 'pear date chutney spices'


def test_only_the_same_kind_of_dish_once_per_title():
    found = fallback._same_dish({'title': 'Egg muffins', 'course_types': []},
                                [{'title': 'Beef stew'}, {'title': 'Oat muffins'}, {'title': 'oat muffins'}])
    assert [c['title'] for c in found] == ['Oat muffins']


def test_route_passes_the_limits_and_rejects_unknown_ones(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from recipe_wrangler.services.adaptation.router import router
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    _wire(monkeypatch, ADAPTED | {'region': 'IE', 'version': 'v'})
    url = '/api/v1/recipes/r/adaptations'
    body = client.get(url, params={'region': 'IE', 'max_minutes': 30, 'max_cost': 'low'}).json()
    assert body['reason_code'] == 'over_user_limits' and body['alternatives'] == [{'recipe_id': 'x'}]
    assert client.get(url, params={'region': 'IE', 'max_cost': 'cheap'}).status_code == 422
