"""Goals (nutrition, sustainability, cost) map onto the adaptation modes; Cheaper alone is the `cost` mode. Nothing here touches a database."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.services.adaptation import adaptation_row as ar
from recipe_wrangler.services.adaptation import fallback
from recipe_wrangler.services.adaptation.combined import passes
from recipe_wrangler.services.adaptation.router import router
from recipe_wrangler.services.adaptation.schemas import AnalysedRecipeRequest, resolve_goals
from recipe_wrangler.services.adaptation.combined import substitute

OK = dict(letter_before='C', letter_after='B', points_before=8, points_after=2, co2_before=1.0, co2_after=0.9, kcal_before=400, kcal_after=500)
GOOD = dict.fromkeys(('energy_kcal', 'sugar_g', 'saturated_fat_g', 'sodium_mg', 'protein_g', 'fibre_g'), 1.0)


def swap(position, saved):
    return dict(position=position, weight_before_g=100, weight_after_g=100, saved_per_serving=saved, to_values=GOOD)


def run(green, points, **kw):
    def evaluate(edits, record):
        after = points.get(tuple(sorted(edits)), 8)
        return dict(grade_before='C', grade_after='C', score_before=8, score_after=after,
                    before_per_serving={'energy_kcal': 400}, after_per_serving={'energy_kcal': 400})
    return substitute([], green, evaluate, {0: (100, 1.0), 1: (100, 5.0)}, {}, lambda *a: 1.0, 1.0, 1.0, **kw)


app = FastAPI()
app.include_router(router)
client = TestClient(app)


@pytest.mark.parametrize('goals,mode,cost', [
    (['nutrition'], 'nutrition', 'any'), (['sustainability'], 'sustainability', 'any'),
    (['nutrition', 'sustainability'], 'combined', 'any'), (['cost'], 'cost', 'cheaper'),
    (['nutrition', 'cost'], 'nutrition_cost', 'cheaper'), (['cost', 'sustainability'], 'sustainability_cost', 'cheaper'),
    (['sustainability', 'cost', 'nutrition'], 'combined', 'cheaper'),
])
def test_every_goal_combination_maps_to_a_mode_and_cost(goals, mode, cost):
    assert resolve_goals(goals, None, 'any', 'x') == (mode, cost)


def test_old_requests_are_unchanged():
    assert resolve_goals(None, None, 'same', 'sustainability') == ('sustainability', 'same')
    assert resolve_goals(None, 'nutrition', 'cheaper', 'sustainability') == ('nutrition', 'cheaper')


@pytest.mark.parametrize('goals,mode,cost', [([], None, 'any'), (['cost'], 'nutrition', 'any'), (['cost'], None, 'same')])
def test_conflicts_are_refused(goals, mode, cost):
    with pytest.raises(ValueError):
        resolve_goals(goals, mode, cost, 'x')


def test_post_payload_resolves_goals_and_keeps_the_old_default():
    base = dict(region='IE', analysis={})
    assert AnalysedRecipeRequest(**base).mode == 'combined'
    p = AnalysedRecipeRequest(goals=['nutrition', 'cost'], **base)
    assert (p.mode, p.cost) == ('nutrition_cost', 'cheaper')
    with pytest.raises(ValueError):
        AnalysedRecipeRequest(goals=['cost'], mode='nutrition', **base)


def test_get_maps_goals_and_echoes_them(monkeypatch):
    seen = {}

    def fake(recipe_id, mode, region, allergens, diet, background=None, cost='any', time='any'):
        seen.update(mode=mode, cost=cost)
        return dict(recipe_id=recipe_id, mode=mode, region=region, version='v', status='no_suggestion', is_adapted=False)

    monkeypatch.setattr(ar, 'adaptation_row', fake)
    url = '/api/v1/recipes/r1/adaptations'
    assert client.get(url, params={'region': 'IE', 'goals': ['cost']}).json()['goals'] == ['cost']
    assert seen == {'mode': 'cost', 'cost': 'cheaper'}
    client.get(url, params={'region': 'IE', 'goals': ['nutrition', 'sustainability', 'cost']})
    assert seen == {'mode': 'combined', 'cost': 'cheaper'}
    client.get(url, params={'region': 'IE'})
    assert seen == {'mode': 'sustainability', 'cost': 'any'}
    assert client.get(url, params={'region': 'IE', 'goals': ['cost'], 'mode': 'nutrition'}).status_code == 422
    assert client.get(url, params={'region': 'IE', 'goals': ['cost'], 'cost': 'same'}).status_code == 422


def test_keep_gate_accepts_no_worse_and_still_refuses_worse():
    same = {**OK, 'letter_after': 'C', 'points_after': 8, 'co2_after': 1.0}
    assert not passes(**same) and passes(**same, keep='cost')
    for worse in ({'points_after': 9, 'letter_after': 'C'}, {'letter_after': 'D', 'points_after': 12}, {'co2_after': 1.01}, {'kcal_after': 501}, {'co2_before': None}):
        assert not passes(**{**same, **worse}, keep='cost'), worse


def test_keep_substitute_takes_a_change_that_only_saves_money():
    flat = {(1,): 8}  # no Nutri-Score gain, no CO2e cut (the swap saves 0)
    assert run([swap(1, 0)], flat) is None
    assert run([swap(1, 0)], flat, keep='cost')['id'] == 's0'
    assert run([swap(1, 0)], flat, keep='cost', price_ok=lambda changes: False) is None
    assert run([swap(1, .3)], {(1,): 10}, keep='cost') is None  # a worse Nutri-Score is never kept


def test_keep_needs_a_price_limit():
    from recipe_wrangler.services.adaptation import combined_live
    with pytest.raises(ValueError):
        combined_live.adapt_active_recipe('r', 'IE', keep='cost')


def stub_swap_row(monkeypatch, status='no_suggestion'):
    monkeypatch.setattr(ar, '_swap_row', lambda *a: dict(recipe_id='r', mode='cost', region='IE', version='live', status=status, is_adapted=False,
                                                         reason_code='no_cheaper_option', reason='x'))


def test_a_recipe_already_in_the_lowest_cost_category_says_so(monkeypatch):
    stub_swap_row(monkeypatch)
    seen = {}
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: {'cost_category': 'low', 'title': 't'})
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: seen.setdefault('args', a) and [])
    row = ar.compute_adaptation_row('r', 'cost', 'IE')
    assert row['reason_code'] == 'already_lowest_cost' and seen['args'][6] == 'cheaper'
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: {'cost_category': 'medium', 'title': 't'})
    assert ar.compute_adaptation_row('r', 'cost', 'IE')['reason_code'] == 'no_cheaper_option'


def test_low_cost_message_only_when_cost_is_asked(monkeypatch):
    stub_swap_row(monkeypatch)
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: {'cost_category': 'low', 'title': 't'})
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [])
    assert ar.compute_adaptation_row('r', 'nutrition', 'IE', cost='any')['reason_code'] == 'no_cheaper_option'
    assert ar.compute_adaptation_row('r', 'nutrition', 'IE', cost='cheaper')['reason_code'] == 'already_lowest_cost'
    assert ar.compute_adaptation_row('r', 'nutrition', 'IE', cost='same')['reason_code'] == 'no_cheaper_option'  # nobody asked for cheaper
    stub_swap_row(monkeypatch, status='not_scored')
    assert ar.compute_adaptation_row('r', 'cost', 'IE')['reason_code'] == 'no_cheaper_option'  # only a recipe that was scored can be 'already lowest'


def test_cost_mode_always_runs_as_cheaper(monkeypatch):
    got = {}
    monkeypatch.setattr(ar, 'compute_adaptation_row', lambda recipe_id, mode, region, allergens, diet, background, cost, time: got.update(cost=cost) or {})
    ar.adaptation_row('r', 'cost', 'IE', allergens=['nuts'])
    assert got['cost'] == 'cheaper'


def test_similar_recipes_for_cost_are_no_worse_not_better(monkeypatch):
    queries = []
    monkeypatch.setattr(fallback, '_search', lambda body: queries.append(body) or [])
    doc = {'title': 'Beef stew', 'cost_category': 'high', 'nutri_points_eu': 8, 'sust_per_serving': 2.0}
    assert fallback.similar_recipes('r', doc, 'cost', 'EU', cost='cheaper') == []
    ranges = [f['range'] for f in queries[0]['query']['bool']['filter'] if 'range' in f]
    assert {'nutri_points_eu': {'lte': 8}} in ranges and {'sust_per_serving': {'lte': 2.0}} in ranges


def test_a_cost_request_with_no_stored_row_runs_through_the_job_runner(monkeypatch):
    from recipe_wrangler.repositories import recipe_adaptations as repo
    from recipe_wrangler.services.adaptation import live_jobs
    for name in ('get_answer', 'get_option', 'get_adaptation', 'get_any_adaptation'):
        monkeypatch.setattr(repo, name, lambda *a, **k: None)
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: None)
    lanes = []
    monkeypatch.setattr(live_jobs, 'run', lambda key, fn, *args, lane: lanes.append(lane))  # None: the run is still going
    body = client.get('/api/v1/recipes/r1/adaptations', params={'region': 'IE', 'goals': ['cost']}).json()
    assert body['status'] == 'pending' and body['mode'] == 'cost' and lanes == ['cost']


def test_the_picked_goal_must_improve_and_the_other_may_not_get_worse():
    healthier = {**OK, 'letter_after': 'C', 'points_after': 7, 'co2_after': 1.0}
    greener = {**OK, 'letter_after': 'C', 'points_after': 8, 'co2_after': 0.9}
    assert passes(**healthier, keep='nutrition_cost') and not passes(**healthier, keep='sustainability_cost')
    assert passes(**greener, keep='sustainability_cost') and not passes(**greener, keep='nutrition_cost')
    assert not passes(**{**healthier, 'co2_after': 1.01}, keep='nutrition_cost')
    assert not passes(**{**greener, 'points_after': 9}, keep='sustainability_cost')
    assert not passes(**{**greener, 'co2_after': 0.91}, keep='sustainability_cost')


@pytest.mark.parametrize('mode,points,co2', [('nutrition_cost', 5, 2.0), ('sustainability_cost', 8, 1.8)])
def test_similar_recipes_improve_the_picked_goal_and_keep_the_other(monkeypatch, mode, points, co2):
    queries = []
    monkeypatch.setattr(fallback, '_search', lambda body: queries.append(body) or [])
    doc = {'title': 'Beef stew', 'cost_category': 'high', 'nutri_points_eu': 8, 'sust_per_serving': 2.0}
    fallback.similar_recipes('r', doc, mode, 'EU', cost='cheaper')
    ranges = [f['range'] for f in queries[0]['query']['bool']['filter'] if 'range' in f]
    assert {'nutri_points_eu': {'lte': points}} in ranges and {'sust_per_serving': {'lte': co2}} in ranges


@pytest.mark.parametrize('mode', ['nutrition_cost', 'sustainability_cost'])
def test_the_new_modes_run_the_guarded_engine(monkeypatch, mode):
    from recipe_wrangler.services.adaptation import combined_live
    got = {}
    monkeypatch.setattr(combined_live, 'adapt_active_recipe', lambda *a, keep: got.update(keep=keep) or {})
    monkeypatch.setattr(fallback, 'price_filter', lambda *a: got.update(price=a[2]))
    ar.MODES[mode][0]('r', 'IE', (), None)
    assert got == {'keep': mode, 'price': 'cheaper'}


def test_tips_say_what_is_kept():
    from recipe_wrangler.services.adaptation.combined_live import _tip
    best = dict(grade_before='C', grade_after='B', points_gained=4, co2_change_pct=-20.0)
    change = [dict(operation='REDUCE_AMOUNT', source_line='100 g butter', matched_label='Butter')]
    assert 'improves from C to B' in _tip(change, best, keep='nutrition_cost') and 'does not rise' in _tip(change, best, keep='nutrition_cost')
    assert 'falls by 20%' in _tip(change, best, keep='sustainability_cost') and 'costs less' in _tip(change, best, keep='sustainability_cost')
