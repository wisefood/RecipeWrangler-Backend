import pytest

from recipe_wrangler.repositories import matching_store as store
from recipe_wrangler.services.adaptation import inline_recipe as ir
from recipe_wrangler.services.adaptation.fallback import _profile_lines
from recipe_wrangler.tools.fetch_recipe_info import fetch_recipe_info_by_id


def analysis(**over):
    line = {'name': 'onion', 'position': 0, 'weight_g': 100.0, 'catalogue_release': 'r1', 'mechanism_version': 'v1'}
    return dict({'title': 'Soup', 'nutrition_source': 'irish', 'nutrition_source_key': 'irish', 'serves': 2, 'directions': ['Boil.'],
                 'ingredients': [line], 'profiling_totals': {'total_energy_kcal_irish': 40.0}}, **over)


def test_sent_recipe_answers_the_reads_only_while_set(monkeypatch):
    monkeypatch.setattr(store, 'deployment', lambda: {'release_id': 'r1'})
    inline = ir._inline(analysis(), 'IE')
    recipe_id = inline['recipe']['recipe_id']
    assert recipe_id.startswith('inline:')
    token = store.inline_recipe.set(inline)
    try:
        assert store.active_profile(recipe_id, 'irish')['profile']['serves'] == 2
        assert store.active_profile(recipe_id, 'hungarian') is None
        assert fetch_recipe_info_by_id(recipe_id)['original_ingredients'] == ['onion']
        assert _profile_lines(recipe_id, 'IE')[1] == 2
    finally:
        store.inline_recipe.reset(token)
    assert store.inline_for(recipe_id) is None


@pytest.mark.parametrize('sent, region, reason', [
    (analysis(), 'HU', 'analysed_for_another_region'),
    (analysis(ingredients=[]), 'IE', 'analysis_incomplete'),
    (analysis(profiling_totals=None), 'IE', 'analysis_incomplete'),
    (analysis(), 'IE', 'profile_outdated'),
])
def test_unusable_analysis_is_refused(monkeypatch, sent, region, reason):
    monkeypatch.setattr(store, 'deployment', lambda: {'release_id': 'r2'})
    with pytest.raises(ir.AnalysisError) as error:
        ir._inline(sent, region)
    assert error.value.reason == reason
