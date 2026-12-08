from recipe_wrangler.services.adaptation import fallback, nutrients

RECORDS = [{'candidate_id': 'a', 'label': 'Pasta, wholewheat', 'collection': 'nutritional_ingredients_eu', 'dataset': 'x', 'v': {'fibre_g': 8}}]


def edits(change, weights=None):
    return nutrients.edits_for([change], weights or {0: 200.0}, RECORDS, 'irish', 4)


def test_swap_cut_half_and_addition_become_evaluator_edits():
    assert edits({'position': 0, 'candidate_id': 'a', 'weight_before_g': 200, 'weight_after_g': 200}) == {0: [(200, {'fibre_g': 8})]}
    assert edits({'position': 0, 'operation': 'REDUCE_AMOUNT', 'reduction_fraction': 0.25}) == {0: [(150.0, None)]}
    assert edits({'position': 0, 'record_label': 'Pasta, wholewheat', 'half_lentils': True}) == {0: [(100.0, None), (100.0, {'fibre_g': 8})]}
    assert edits({'category': 'add_fibre', 'candidate_id': 'a', 'grams_per_serving': 40}) == {'add': [(160, {'fibre_g': 8}, True)]}


def test_changed_profile_or_unknown_food_gives_nothing():
    assert edits({'position': 0, 'candidate_id': 'a', 'weight_before_g': 100}) is None
    assert edits({'position': 0, 'candidate_label': 'nothing like it'}) is None


def test_similar_recipes_carry_their_nutrients(monkeypatch):
    monkeypatch.setattr(fallback, '_profile_nutrients', lambda ids, region: {'x': {'energy_kcal': 300}})
    assert fallback._with_nutrients([{'recipe_id': 'x'}, {'recipe_id': 'y'}], 'IE') == [
        {'recipe_id': 'x', 'nutrients_per_serving': {'energy_kcal': 300}}, {'recipe_id': 'y', 'nutrients_per_serving': None}]


def test_swap_that_does_not_match_the_text_gives_no_nutrients():
    assert nutrients.matches_text([{'position': 0}], {'changed_positions': [0]})
    assert not nutrients.matches_text([{'position': 3}], {'changed_positions': [0, 1]})


def test_restrictions_check_the_shown_line_even_when_swap_names_another_food(monkeypatch):
    from recipe_wrangler.services.adaptation import nutrition_adaptation as na
    monkeypatch.setattr(na, 'USE_TAGS', False)
    row = {'status': 'adapted', 'original': {'lines': ['200g rice']}, 'adapted': {'lines': ['200g peanut butter'], 'changed_positions': [0]},
           'swap': [{'operation': 'SWAP_FOOD', 'candidate_label': 'Rice, brown'}]}
    assert na.restrict_stored_row(row, allergens=['peanuts'])['reason_code'] == 'alternatives_add_allergen'
