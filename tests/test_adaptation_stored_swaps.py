"""Stored swap candidates: the user's filters first, then the LLM judges what is left, else similar recipes."""
from types import SimpleNamespace

import pytest

from recipe_wrangler.services.adaptation import stored_swaps as S


def candidate(label):
    return {'position': 0, 'from_label': 'Beef, mince', 'to_label': label, 'source_line': '200g beef mince', 'partial': False,
            'weight_before_g': 200, 'weight_after_g': 200}


@pytest.fixture
def setup(monkeypatch):
    data = {'run_id': 'run', 'nutrition': [], 'values': {},
            'green': {'status': 'adapted', 'candidates': [candidate('Turkey, mince'), candidate('Chicken, mince')]}}
    snapshot = SimpleNamespace(recipe_id='r', ingredients=[SimpleNamespace(original_text='200g beef mince', name='beef mince')])
    monkeypatch.setattr(S.repo, 'get_candidates', lambda *a: data)
    monkeypatch.setattr(S, '_load', lambda *a: ({'run_id': 'run', 'profile': {'details': []}}, snapshot, {'title': 'Chilli'}))
    monkeypatch.setattr(S, '_options', lambda *a: iter(
        [{'recipe_id': 'r', 'status': 'adapted', 'name': c['to_label'], 'swap': {'candidate_label': c['to_label']},
          'adapted': {'steps': ['old']}, 'benefit': {'notes': []}} for c in a[7]]))
    return data


def pick(**options):
    return S.pick('r', 'sustainability', 'IE', allergens=options.pop('allergens', ('peanuts',)), **options)


def test_first_approved_swap_wins_and_gets_the_corrected_steps(setup, monkeypatch):
    monkeypatch.setattr(S, 'judge', lambda row: {'swap_ok': row['name'] == 'Chicken, mince', 'steps': ['new'], 'notes': ['Cook through.']})
    row = pick()
    assert row['name'] == 'Chicken, mince'
    assert row['adapted']['steps'] == ['new']
    assert row['benefit']['notes'] == [{'kind': 'method', 'text': 'Cook through.'}]


def test_every_swap_rejected_leaves_no_suggestion(setup, monkeypatch):
    monkeypatch.setattr(S, 'judge', lambda row: {'swap_ok': False})
    row = pick()
    assert (row['status'], row['reason_code']) == ('no_suggestion', 'swap_not_convincing')


def test_no_verdict_never_shows_an_unchecked_swap(setup, monkeypatch):
    monkeypatch.setattr(S, 'judge', lambda row: None)
    assert pick()['reason_code'] == 'swap_not_checked'


def test_an_allergen_removes_swaps_before_the_llm_is_asked(setup, monkeypatch):
    setup['green']['candidates'] = [candidate('Peanuts, roasted')]
    monkeypatch.setattr(S, 'judge', lambda row: pytest.fail('asked'))
    assert pick()['reason_code'] == 'alternatives_add_allergen'


def test_a_recipe_with_the_allergen_is_not_suitable(setup):
    assert S.pick('r', 'sustainability', 'IE', diet='vegan')['status'] == 'not_suitable_for_user'


def test_stale_or_missing_candidates_fall_through(setup, monkeypatch):
    setup['run_id'] = 'older'
    assert pick() is None
    monkeypatch.setattr(S.repo, 'get_candidates', lambda *a: None)
    assert pick() is None


def test_a_stored_verdict_is_not_bought_again(monkeypatch):
    monkeypatch.setattr(S.repo, 'get_review', lambda key: {'swap_ok': True})
    row = {'recipe_id': 'r', 'original': {'lines': ['a'], 'steps': []}, 'adapted': {'lines': ['b']}}
    assert S.judge(row) == {'swap_ok': True}
