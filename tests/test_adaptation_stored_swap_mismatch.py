"""A stored nutrition row whose `swap` names another change than its text is never answered as one suggestion.

Production, 15 Dec (recipe 2f076ea7, SI, "Crêpes with curd cheese, gratinated"): migration 20261208_0013 ran again after the bundle restore
and put the first load's sugar cut back into `swap`, while title, lines, benefit and the stored answer show the regenerated cheese swap.
An unrestricted request read the stored answer (cheese, consistent); `diet=vegetarian` read the row and answered the sugar cut as `swap`
beside the cheese text and benefit."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.repositories import recipe_adaptations as repo
from recipe_wrangler.services.adaptation import adaptation_row as ar
from recipe_wrangler.services.adaptation import live_jobs
from recipe_wrangler.services.adaptation import nutrition_adaptation as na
from recipe_wrangler.services.adaptation.router import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)

LINES = ['4 eggs', '300g Cheese, fresh, queso fresco', '40g Sugar, white', '300g Whipping cream, liquid, at least 30% milkfat']
SOFT = "Uncured soft cheese, spreadable, plain, in tray, reduced fat, from cow's milk"
CHEESE = {'position': 1, 'operation': 'SWAP_FOOD', 'category': 'descriptor_lower-fat', 'source_line': '300g Cheese, fresh, queso fresco',
          'matched_label': 'Cheese, fresh, queso fresco', 'candidate_label': SOFT, 'weight_before_g': 300.0, 'weight_after_g': 300.0}
SUGAR = {'position': 2, 'operation': 'REDUCE_AMOUNT', 'category': 'sugar', 'source_line': '40g Sugar, white', 'matched_label': 'Sugar, white',
         'reason': 'use a quarter less sugar/honey; sweetness and texture stay recognisable', 'reduction_fraction': 0.25,
         'weight_before_g': 40.0, 'weight_after_g': 30.0}
COHERENT = dict(recipe_id='r1', mode='nutrition', region='SI', version='2026-12-09', status='adapted', is_adapted=True, reason_code=None,
                original={'title': 'Crêpes with curd cheese, gratinated', 'lines': LINES, 'steps': ['Bake.']},
                adapted={'title': 'Crêpes with curd cheese, gratinated', 'lines': [LINES[0], f'300g {SOFT}', *LINES[2:]], 'steps': ['Bake.'],
                         'changed_positions': [1]},
                swap=[CHEESE],
                benefit={'facet': 'nutrition', 'tip': 'Using reduced fat uncured soft cheese: the Nutri-Score improves from D to C.',
                         'swap': [{'from': 'cheese', 'to': 'cheese', 'from_record': 'Cheese, fresh, queso fresco', 'to_record': SOFT}]},
                provenance={'text': 'llm_rewrite', 'grade_before': 'Nutriscore_D', 'grade_after': 'Nutriscore_C', 'native_region': 'SI'})
# what the production row holds: the migration's sugar cut in `swap` and `grade_after`, everything else from the regenerated cheese swap
CLOBBERED = dict(COHERENT, swap=[SUGAR], provenance=dict(COHERENT['provenance'], grade_after='Nutriscore_D'))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv('ADAPT_SWAP_REVIEW', raising=False)
    monkeypatch.setattr(na, 'USE_TAGS', False)
    monkeypatch.setattr('recipe_wrangler.services.adaptation.fallback.recipe_doc', lambda _: None)
    monkeypatch.setattr(ar, '_with_nutrients', lambda row: dict(row, nutri_score={'before': 'D', 'after': 'C'}))
    monkeypatch.setattr(repo, 'get_answer', lambda *a: None)
    monkeypatch.setitem(ar.MODES, 'nutrition', (lambda *a: pytest.fail('the live engine must not run'), False, ar.MODES['nutrition'][2]))
    live_jobs.reset()
    yield
    live_jobs.reset()


def get(**params):
    return client.get('/api/v1/recipes/r1/adaptations', params=dict(mode='nutrition', region='SI', **params)).json()


@pytest.mark.parametrize('params', [{'diet': 'vegetarian'}, {'allergens': ['peanuts']}, {}])
def test_a_row_whose_swap_names_another_change_is_refused_whole(monkeypatch, params):
    monkeypatch.setattr(repo, 'get_adaptation', lambda *a: dict(CLOBBERED))
    body = get(**params)
    assert body['status'] == 'not_scored' and body['is_adapted'] is False and body['reason_code'] == 'stored_swap_mismatch'
    assert body['swap'] is None and body['adapted'] is None and body['benefit'] is None and body.get('nutri_score') is None
    assert body['reason'] == ar.MODES['nutrition'][2]['stored_swap_mismatch']


@pytest.mark.parametrize('params', [{'diet': 'vegetarian'}, {'allergens': ['peanuts']}])
def test_a_coherent_row_answers_a_restricted_request_with_one_swap(monkeypatch, params):
    monkeypatch.setattr(repo, 'get_adaptation', lambda *a: dict(COHERENT))
    body = get(**params)
    assert body['status'] == 'adapted' and body['reason_code'] is None
    assert [c['position'] for c in body['swap']] == body['adapted']['changed_positions'] == [1]
    assert body['swap'][0]['candidate_label'] == body['benefit']['swap'][0]['to_record'] == SOFT


def test_a_swap_stored_as_one_object_and_an_addition_still_match():
    assert ar._swap_matches_text(dict(COHERENT, swap=CHEESE))
    assert ar._swap_matches_text(dict(COHERENT, swap=[{'addition': 'lentils', 'grams_per_serving': 40}], adapted=dict(COHERENT['adapted'], changed_positions=[4])))
    assert not ar._swap_matches_text(dict(COHERENT, swap=SUGAR))


def test_sustainability_rows_are_not_judged_by_the_nutrition_rule(monkeypatch):
    stored = dict(COHERENT, mode='sustainability', swap=dict(SUGAR, operation='SWAP_FOOD', candidate_label='Honey'))
    monkeypatch.setattr(repo, 'get_adaptation', lambda *a: dict(stored))
    assert ar._swap_row('r1', 'sustainability', 'SI', (), None, None)['status'] == 'adapted'
