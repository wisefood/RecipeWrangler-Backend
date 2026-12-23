"""POST /recipes/adapt end to end on one recorded recipe (lamb curry). The engines, checks and answer are the real ones; only the
databases and the model are replaced."""
import copy
import gzip
import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.pricing import cost_calculator, recipe_cost_categories
from recipe_wrangler.repositories import matching_store as store
from recipe_wrangler.services.adaptation import fallback, inline_recipe, nutritional_variants, production_candidates, router, stored_swaps, sustainability_live
from recipe_wrangler.services.adaptation import nutrition_adaptation as na

RECORDED = json.loads(gzip.decompress((Path(__file__).parent / 'fixtures' / 'adapt_lamb_curry.json.gz').read_bytes()))
RELEASE = RECORDED['analysis']['ingredients'][0]['catalogue_release']


class Model:
    """Answers like the hosted model: takes the first candidate and writes the new food (or `says`) where the recipe named the lamb."""
    says, down, swap_ok, calls, case = None, False, True, None, None

    def __call__(self, messages, schema, max_tokens):
        Model.calls.append(schema)
        if Model.down:
            raise RuntimeError('model down')
        sent = json.loads(messages[1]['content'].split('\n\nYour previous answer')[0])
        if schema == 'ChoiceOut':
            return json.dumps({'choice': sent['candidates'][0]['id'], 'reason': 'works in a curry'})
        if schema == 'RewriteOut':
            line = sent['changed_ingredient_lines_input'][0]
            food = Model.says or ('turkey' if 'turkey' in line['proposed'].lower() else 'chicken')
            swap = lambda text: re.sub(r'\blamb\b', food, re.sub(r'^\d+\. ', '', text))  # noqa: E731
            return json.dumps({'title': swap(sent['title']), 'ingredient_lines': [{'position': line['position'], 'new': f'450g {food}'}],
                               'instructions': [{'source_steps': [n], 'text': swap(s)} for n, s in enumerate(sent['steps'], 1)],
                               'tip': f'We use {food} instead of lamb while {{benefit}}.'})
        return json.dumps({'steps_fit': True, **({'swap_ok': Model.swap_ok} if schema == 'JudgeOut' else {})})


EUR_PER_KG = {'lamb': 12, 'turkey': 8, 'chicken': 6}  # everything else 1


def prices(lines, serves, region, calibration=None):
    per_kg = lambda name: next((p for food, p in EUR_PER_KG.items() if food in name.lower()), 1)  # noqa: E731
    return {'recipe_cost_category': 'high', 'ingredients': [dict(line, cost_status='costed') for line in lines],
            'matched_cost_lower_bound_per_serving_eur': sum(line['weight_g'] * per_kg(line['name']) for line in lines) / 1000 / serves}


@pytest.fixture
def client(monkeypatch):
    def refuse(name):
        def call(*args, **kwargs):
            raise AssertionError('the endpoint must not write: ' + name)
        return call

    monkeypatch.setattr(store, 'deployment', lambda: {'release_id': RELEASE, 'mode': 'new'})
    monkeypatch.setattr(store, 'composition_records', lambda release, collection, *, candidate_id=None, native_id=None: copy.deepcopy(
        [r for r in RECORDED['compositions'] if r['collection'] == collection and (r['candidate_id'] == candidate_id if candidate_id else r['native_id'] == native_id)]))
    for name in ('save_run', 'insert_run', 'persist_profile_record', 'enqueue_projection', 'store_candidate_match'):
        monkeypatch.setattr(store, name, refuse(name))
    monkeypatch.setitem(na._RECORDS, RELEASE, copy.deepcopy(RECORDED['pool']))
    monkeypatch.setattr(sustainability_live, '_POOLS', {})
    monkeypatch.setattr(na, 'USE_TAGS', False)
    monkeypatch.setattr(fallback, '_search', lambda body: [])
    # further candidates from the graph and the database: none, the swaps come from the recorded food records
    monkeypatch.setattr(nutritional_variants, 'nutritional_variant_records', lambda *args: [])
    monkeypatch.setattr(production_candidates, 'food_part_candidate_records', lambda *args: ([], []))
    monkeypatch.setattr(production_candidates, 'production_candidate_records', lambda *args: ([], []))
    for module in (recipe_cost_categories, fallback):
        monkeypatch.setattr(module, 'load_recipe_cost_calibration', lambda region: None)
    for module in (cost_calculator, fallback):
        monkeypatch.setattr(module, 'calculate_recipe_cost_profile', prices)
    monkeypatch.setattr(inline_recipe, '_BUILT', {})
    monkeypatch.setattr(inline_recipe, '_REVIEWS', {})
    monkeypatch.setattr(stored_swaps, '_Hosted', Model)
    monkeypatch.setattr(Model, 'calls', [])
    app = FastAPI()
    app.include_router(router.router)
    return TestClient(app)


def ask(client, analysis=None, **body):
    return client.post('/api/v1/recipes/adapt', json={'region': 'IE', 'analysis': analysis or copy.deepcopy(RECORDED['analysis']), **body})


def test_nutrition_swap_with_the_models_text_and_recalculated_numbers(client):
    answer = ask(client, mode='nutrition')
    row = answer.json()
    assert answer.status_code == 200 and row['status'] == 'adapted' and row['recipe_id'].startswith('inline:')
    assert row['provenance']['text'] == 'llm_rewrite' and Model.calls == ['ChoiceOut', 'RewriteOut', 'ReviewOut']
    assert row['original']['lines'][0] == '450g / 1lb of stewing lamb' and row['adapted']['title'] == 'Leftover turkey curry'
    assert 'turkey' in row['adapted']['lines'][0] and row['adapted']['lines'][1:] == row['original']['lines'][1:]
    # 450 g for 4 people, lamb (174 kcal, 4.4 g saturated fat per 100 g) to turkey (102 kcal, 0.28 g)
    before, after = row['nutrients_per_serving']['before'], row['nutrients_per_serving']['after']
    assert before['energy_kcal'] - after['energy_kcal'] == pytest.approx(4.5 * (174 - 102) / 4, abs=0.2)
    assert before['saturated_fat_g'] - after['saturated_fat_g'] == pytest.approx(4.5 * (4.4 - 0.28) / 4, abs=0.1)


def test_sustainability_swap_reports_what_leaves_the_recipe_total(client):
    row = ask(client, mode='sustainability').json()
    assert row['status'] == 'adapted' and row['provenance']['text'] == 'llm_rewrite' and row['swap']['candidate_label'] == 'chicken'
    metric, swap = row['benefit']['metric'], row['swap']
    assert metric['before'] - metric['after'] == pytest.approx(0.45 * (swap['from_cf'] - swap['to_cf']) / 4, abs=1e-3)
    assert row['benefit']['tip_source'] == 'code' and 'lamb with chicken' in row['benefit']['tip']


@pytest.mark.parametrize('body, mode', [({}, 'combined'), ({'goals': ['nutrition', 'cost']}, 'nutrition_cost'), ({'goals': ['sustainability', 'cost']}, 'sustainability_cost'),
                                        ({'goals': ['cost']}, 'cost')])
def test_code_written_modes_and_goals(client, body, mode):
    row = ask(client, **body).json()
    assert row['status'] == 'adapted' and row['mode'] == mode and row['provenance']['text'] == 'code_line_only'
    assert Model.calls == ['ReviewOut'] and 'lamb' not in ' '.join([row['adapted']['title'], *row['adapted']['steps']]).lower()
    assert row['goals'] == body.get('goals')


@pytest.mark.parametrize('mode', ['nutrition', 'sustainability'])
def test_without_the_model_the_code_written_answer_is_given_and_not_kept(client, monkeypatch, mode):
    monkeypatch.setattr(Model, 'down', True)
    row = ask(client, mode=mode).json()
    assert row['status'] == 'adapted' and row['provenance']['llm_status'] == 'unavailable' and '→' not in ' '.join(row['adapted']['lines'])
    monkeypatch.setattr(Model, 'down', False)
    assert ask(client, mode=mode).json()['provenance']['text'] == 'llm_rewrite'


def test_a_rewrite_that_keeps_the_old_food_is_refused(client, monkeypatch):
    monkeypatch.setattr(Model, 'says', 'lamb')
    row = ask(client, mode='sustainability').json()
    assert Model.calls.count('RewriteOut') == 2 and row['provenance']['llm_status'] == 'rewrite_failed'
    assert row['adapted']['title'] == 'Leftover chicken curry' and row['adapted']['lines'][0] == 'Use chicken instead of 450g / 1lb of stewing lamb'


def test_the_same_request_is_paid_once(client):
    first = ask(client, mode='nutrition').json()
    paid = len(Model.calls)
    assert ask(client, mode='nutrition').json() == first and len(Model.calls) == paid


def test_a_recipe_that_breaks_the_users_diet_gets_no_swap(client):
    row = ask(client, mode='nutrition', diet='vegetarian').json()
    assert row['status'] == 'not_suitable_for_user' and row['swap'] is None and 'lamb' in row['offending'][0]


def test_with_an_allergy_the_checked_swap_is_reused_when_it_is_safe(client, monkeypatch):
    monkeypatch.setenv('ADAPT_SWAP_REVIEW', '1')
    row = ask(client, mode='sustainability', allergens=['fish']).json()
    assert row['status'] == 'adapted' and row['swap']['candidate_label'] == 'chicken' and 'JudgeOut' not in Model.calls


@pytest.mark.parametrize('swap_ok, status', [(True, 'adapted'), (False, 'no_suggestion')])
def test_another_swap_is_shown_only_after_the_models_verdict(client, monkeypatch, swap_ok, status):
    monkeypatch.setenv('ADAPT_SWAP_REVIEW', '1')
    monkeypatch.setattr(Model, 'swap_ok', swap_ok)
    monkeypatch.setitem(EUR_PER_KG, 'chicken', 20)  # the default swap is now too expensive for this user
    row = ask(client, mode='sustainability', allergens=['fish'], cost='cheaper').json()
    assert 'JudgeOut' in Model.calls and row['status'] == status
    assert row['swap']['candidate_label'] == 'turkey' if swap_ok else row['reason_code'] == 'swap_not_convincing'


def _changed(change):
    analysis = copy.deepcopy(RECORDED['analysis'])
    change(analysis)
    return analysis


@pytest.mark.parametrize('change, code, detail', [
    (lambda a: [line.update(catalogue_release='older') for line in a['ingredients']], 409, 'profile_outdated'),
    (lambda a: a.update(nutrition_source='hungarian'), 422, 'analysed_for_another_region'),
    (lambda a: a.pop('profiling_totals'), 422, 'analysis_incomplete'),
    (lambda a: a.update(ingredients=a['ingredients'] * 20), 422, 'analysis_incomplete'),
    (lambda a: a['profiling_totals'].update(total_energy_kcal_irish=1.0), 422, None),
    (lambda a: a['ingredients'][0]['selected_composition_facts']['values_per_100g'].update(energy_kcal=1.0), 422, None),
])
def test_an_outdated_partial_or_edited_analysis_is_refused(client, change, code, detail):
    answer = ask(client, _changed(change), mode='nutrition')
    assert answer.status_code == code and not Model.calls
    assert detail in (None, answer.json()['detail'])
