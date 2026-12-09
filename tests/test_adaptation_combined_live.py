from recipe_wrangler.services.adaptation import adaptation_row as rows, combined_live, fallback

BEST = {'changes': [{'position': 0, 'to_label': 'lentils', 'from_label': 'beef mince', 'source_line': '400g beef', 'partial': False,
                     'weight_before_g': 400, 'weight_after_g': 400},
                    {'position': 2, 'operation': 'REDUCE_AMOUNT', 'weight_after_g': 2.0}],
        'grade_before': 'D', 'grade_after': 'C', 'points_gained': 5, 'co2_change_pct': -40.0, 'kcal_change': -50}


def test_row_describes_both_changes():
    row = combined_live.build_row('r', 'IE', 'Stew', {0: '400g beef', 1: 'carrot', 2: '5g salt'}, ['Cook.'], BEST)
    assert row['status'] == 'adapted' and row['mode'] == 'combined'
    assert row['adapted']['lines'] == ['Use cooked lentils instead of 400g beef', 'carrot', '5g salt (use 2 g)']
    assert row['adapted']['changed_positions'] == [0, 2]
    assert row['swap'][0]['candidate_label'] == 'cooked lentils' and row['benefit']['metric']['co2_change_pct'] == -40.0


def test_retrieval_must_beat_both_goals_and_not_add_too_many_calories(monkeypatch):
    seen = []
    monkeypatch.setattr(fallback.es, 'build_es_query', lambda c: {'query': {'bool': {'filter': [], 'must': [], 'must_not': []}}})
    monkeypatch.setattr(fallback, '_search', lambda body: seen.append(body['query']['bool']['filter']) or
                        [{'_source': {'recipe_id': i, 'title': f'Stew {i}'}} for i in ('light', 'heavy', 'unknown')])
    monkeypatch.setattr(fallback, '_calories', lambda ids, region: {'r': 500.0, 'light': 450.0, 'heavy': 700.0})
    monkeypatch.setattr(fallback, '_with_nutrients', lambda found, region: found)
    doc = {'title': 'Beef stew', 'nutri_points_ie': 8, 'sust_per_serving': 2.0}
    found = fallback.similar_recipes('r', doc, 'combined', 'IE')
    assert [c['recipe_id'] for c in found] == ['light']
    assert seen[0] == [{'range': {'nutri_points_ie': {'lte': 5}}}, {'range': {'sust_per_serving': {'lte': 1.8}}}]


def test_half_swap_is_priced_as_half_old_and_half_new(monkeypatch):
    priced = []
    monkeypatch.setattr(fallback, '_profile_lines', lambda *a: ([{'position': 0, 'name': 'beef', 'weight_g': 400}], 4))
    monkeypatch.setattr(fallback, 'load_recipe_cost_calibration', lambda region: None)
    monkeypatch.setattr(fallback, 'calculate_recipe_cost_profile', lambda items, *a, **k: priced.append([(x['name'], x['weight_g']) for x in items]) or
                        {'ingredients': [{'position': i, 'cost_status': 'costed'} for i in range(len(items))], 'recipe_cost_category': 'low',
                         'matched_cost_lower_bound_per_serving_eur': 1.0})
    row = {'region': 'IE', 'swap': [{'position': 0, 'candidate_label': 'lentils', 'half': True, 'weight_after_g': 200}]}
    assert fallback.swap_cost_check('r', row) == 'same'
    assert priced[1] == [('beef', 200.0), ('lentils', 200.0)]


def test_combined_goes_through_the_same_route_logic(monkeypatch):
    monkeypatch.setattr(rows, '_swap_row', lambda *a: {'status': 'no_suggestion', 'reason_code': 'no_option_for_both'})
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: {'title': 'Beef stew'})
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [])
    assert rows.adaptation_row('r', 'combined', 'IE')['alternatives'] == []


BEEF_TO_CHICKEN = {'grade_before': 'B', 'grade_after': 'A', 'points_gained': 1, 'co2_change_pct': -78.2, 'kcal_change': -27.7,
        'changes': [{'position': 0, 'source_line': '450g lean minced beef', 'from_label': 'Beef, mince', 'to_label': 'Chicken, minced meat, 8 % fat, raw',
                     'partial': False, 'weight_before_g': 450, 'weight_after_g': 450}]}


def test_combined_row_has_a_code_written_tip_and_cook_names():
    from recipe_wrangler.services.adaptation.combined_live import build_row
    row = build_row('r', 'IE', 'Lasagne', {0: '450g lean minced beef', 1: '1 onion'}, ['Cook.'], BEEF_TO_CHICKEN)
    assert row['adapted']['lines'][0] == 'Use chicken mince instead of 450g lean minced beef'
    assert row['benefit']['tip'] == ('We replace the beef with chicken mince: the Nutri-Score improves from B to A '
                                     'and the footprint falls by 78% (CO2e per serving).')
    assert row['benefit']['tip_source'] == 'code' and row['benefit']['swap'] == [{'from': 'beef', 'to': 'chicken mince'}]
    assert row['swap'][0]['candidate_label'] == 'chicken mince'  # the name the cost check prices, as in the stored sustainability rows


def test_pending_row_says_when_to_poll_again():
    assert rows._pending_row('r', 'combined', 'IE')['retry_after_seconds'] == rows.RETRY_AFTER_SECONDS


def test_identity_queries_use_the_indexed_expression():
    """The identity index is on COALESCE(base_identity, main_ingredient); a filter on base_identity alone cannot use it (267 ms instead of 2 ms)."""
    import inspect
    import re

    from recipe_wrangler.repositories import matching_store
    from recipe_wrangler.services.adaptation import nutritional_variants
    norm = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
    indexed = norm("COALESCE(c.annotation->'text_annotation'->'facets'->>'base_identity', c.annotation->'text_annotation'->>'main_ingredient')=:identity")
    for source in (inspect.getsource(nutritional_variants.nutritional_variant_records), inspect.getsource(matching_store.food_part_composition_records)):
        assert indexed in norm(source)


def test_candidate_profile_is_matched_once_per_release_region_and_name(monkeypatch):
    from types import SimpleNamespace

    import json

    from recipe_wrangler.matching import runtime
    from recipe_wrangler.repositories import matching_store
    from recipe_wrangler.services.adaptation import production_candidates as pc
    calls = []

    class Engine:
        def calculate(self, **kw):
            calls.append(kw['title'])
            return {'details': [{'catalogue_release': 'r', 'collection': 'c', 'selected_candidate_id': kw['title'],
                                 'selected_composition_facts': {'native_id': 7, 'nutrients': {}}, 'debug': ()}]}
    monkeypatch.setattr(runtime, 'engine', lambda release: Engine())
    table = {}
    monkeypatch.setattr(matching_store, 'cached_candidate_match',
                        lambda *key: (key in table, table.get(key)))
    monkeypatch.setattr(matching_store, 'store_candidate_match',
                        lambda *a: table.__setitem__(a[:3], json.loads(json.dumps(a[3]))))
    pc._matched_profile.cache_clear()
    snap = SimpleNamespace(input_policy='production_estimate', release_id='r1', nutrition_source='irish')
    expected = {'catalogue_release': 'r', 'collection': 'c', 'selected_candidate_id': 'turkey',
                'selected_composition_facts': {'collection': None, 'source_key': None, 'native_id': 7}}
    assert pc._candidate_profile(snap, 'turkey') == pc._candidate_profile(snap, 'turkey') == expected
    pc._candidate_profile(SimpleNamespace(snap.__dict__ | {'nutrition_source': 'hungarian'}), 'turkey')
    pc._candidate_profile(SimpleNamespace(snap.__dict__ | {'release_id': 'r2'}), 'turkey')
    assert calls == ['turkey', 'turkey', 'turkey']  # a new region or release is matched again
    pc._matched_profile.cache_clear()  # a new process reads the stored reference
    assert pc._candidate_profile(snap, 'turkey') == expected and len(calls) == 3


def test_new_food_is_named_like_a_cook_and_half_swaps_are_not_offered():
    from recipe_wrangler.services.adaptation.combined import substitute
    name = combined_live._name
    assert name({'category': 'canned_chickpeas_to_cooked', 'candidate_label': 'Chick pea, boiled/cooked in water'}) == 'cooked chickpeas'
    assert name({'category': 'brown_rice', 'candidate_label': 'Rice, brown, basmati, raw'}) == 'brown rice'
    assert name({'category': 'descriptor_lower-salt', 'candidate_label': 'Mustard low sodium', 'matched_label': 'Mustard'}) == 'low-sodium mustard'
    assert name({'operation': 'REPLACE_INGREDIENT', 'candidate_label': 'Milk skimmed'}) == 'skimmed milk'
    assert name({'operation': 'REPLACE_INGREDIENT', 'candidate_label': 'Barley, wholegrain, raw'}) == 'wholegrain barley'
    half = {'position': 0, 'to_label': 'lentils', 'to_values': {k: 1 for k in ('energy_kcal', 'sugar_g', 'saturated_fat_g', 'sodium_mg', 'protein_g', 'fibre_g')},
            'partial': True, 'weight_before_g': 400, 'weight_after_g': 400, 'saved_per_serving': 1.0}
    evaluate = lambda *a: (_ for _ in ()).throw(AssertionError('a half swap was evaluated'))
    assert substitute([], [half], evaluate, {0: (400, 5.0)}, {}, lambda *a: 1.0, 2.0, 1) is None



def test_tip_names_for_tinned_stock_salt_and_light_meat():
    f = combined_live._old_food
    assert f({'category': 'canned_chickpeas_to_cooked', 'source_line': '400g can chick peas, drained'}) == 'tinned chickpeas'
    assert f({'category': 'reduced_salt_stock', 'source_line': '1 chicken stock cube'}) == 'stock cube'
    n = combined_live._name
    assert n({'category': 'descriptor_lower-salt', 'candidate_label': 'Salt low sodium LoSalt', 'matched_label': 'Salt'}) == 'low-sodium salt'
    assert n({'category': 'descriptor_wholegrain', 'candidate_label': 'Pasta, wholewheat, spaghetti, dried, raw', 'matched_label': 'Pasta, white, dried, raw'}) == 'wholegrain pasta'
    assert n({'operation': 'REPLACE_INGREDIENT', 'candidate_label': 'Chicken, light meat, raw'}) == 'chicken'
    assert n({'operation': 'REPLACE_INGREDIENT', 'candidate_label': 'Cheese, semi-hard, low-fat, mozzarella, norwegian'}) == 'mozzarella'


def test_an_a_grade_recipe_with_nothing_better_says_so(monkeypatch):
    monkeypatch.setattr(rows, '_swap_row', lambda *a: {'status': 'no_suggestion', 'reason_code': 'no_option_for_both', 'reason': 'x'})
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: {'nutri_score_ie': 'A'})
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [])
    row = rows.compute_adaptation_row('r', 'combined', 'IE')
    assert row['reason_code'] == 'already_healthy' and 'already scores Nutri-Score A' in row['reason']


def test_one_goal_tip_and_similar_recipes_come_first(monkeypatch):
    best = dict(BEEF_TO_CHICKEN, goal='sustainability', grade_before='A', grade_after='A', points_gained=0)
    row = combined_live.build_row('r', 'IE', 'Lasagne', {0: '450g lean minced beef'}, ['Cook.'], best, True)
    assert row['benefit']['tip'] == 'We replace the beef with chicken mince: the footprint falls by 78% (CO2e per serving) and the Nutri-Score stays A.'
    assert row['benefit']['one_goal'] == 'sustainability'
    monkeypatch.setattr(rows, '_swap_row', lambda *a: dict(row, status='adapted'))
    monkeypatch.setattr(fallback, 'recipe_doc', lambda _: {'title': 'Lasagne'})
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [{'recipe_id': 'x'}])
    out = rows.compute_adaptation_row('r', 'combined', 'IE')
    assert out['status'] == 'no_suggestion' and out['reason_code'] == 'better_on_both' and out['alternatives']
    monkeypatch.setattr(fallback, 'similar_recipes', lambda *a: [])
    monkeypatch.setattr(rows, '_with_nutrients', lambda r: r)
    assert rows.compute_adaptation_row('r', 'combined', 'IE')['status'] == 'adapted'
