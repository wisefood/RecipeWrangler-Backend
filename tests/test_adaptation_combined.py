from recipe_wrangler.services.adaptation.combined import choose, passes, substitute

OK = dict(letter_before='C', letter_after='B', points_before=8, points_after=2, co2_before=1.0, co2_after=0.9, kcal_before=400, kcal_after=500)


def test_boundaries_pass():
    assert passes(**OK)
    assert passes(**{**OK, 'letter_after': 'C', 'points_after': 5})
    assert passes(**{**OK, 'letter_after': 'C', 'points_after': 7})  # same letter, one point better


def test_each_rule_fails():
    for change in ({'letter_after': 'C', 'points_after': 8}, {'letter_after': 'C', 'points_after': 10}, {'letter_after': 'D', 'points_after': 12}, {'co2_after': 0.91}, {'kcal_after': 501},
                   {'co2_before': None}, {'co2_before': 0.0, 'co2_after': 0.0}, {'kcal_after': None}):
        assert not passes(**{**OK, **change}), change


def test_nutrition_only_ignores_co2():
    assert passes(**{**OK, 'co2_after': None}, need_co2=False)


def c(i, p, co2, n=1):
    return dict(id=i, points_gained=p, co2_cut=co2, n_changes=n)


def test_balanced_choice():
    cands = [c('a', 8, .12), c('b', 6, .30), c('c', 3, .45)]
    assert choose(cands)['id'] == choose(cands[::-1])['id'] == 'b'


def test_dominated_dropped_and_ties():
    assert choose([c('a', 3, .1), c('b', 4, .2)])['id'] == 'b'
    assert choose([c('b', 5, .2, 2), c('a', 5, .2, 1)])['id'] == 'a'
    assert choose([]) is None


GOOD = dict.fromkeys(('energy_kcal', 'sugar_g', 'saturated_fat_g', 'sodium_mg', 'protein_g', 'fibre_g'), 1.0)


def fake_evaluate(points_by_positions):
    def evaluate(edits, record):
        after = points_by_positions.get(tuple(sorted(edits)), 8)
        return dict(grade_before='C', grade_after='B' if after < 5 else 'C', score_before=8, score_after=after,
                    before_per_serving={'energy_kcal': 400}, after_per_serving={'energy_kcal': 400})
    return evaluate


def cut(position, i=1):
    return dict(id=i, changes=[dict(position=position, operation='REDUCE_AMOUNT', weight_after_g=90)])


def swap(position, saved, values=GOOD):
    return dict(position=position, weight_before_g=100, weight_after_g=100, saved_per_serving=saved, to_values=values)


def run(pack, green, points, **kw):
    return substitute(pack, green, fake_evaluate(points), {0: (100, 1.0), 1: (100, 5.0)}, {}, lambda *a: 1.0, 1.0, 1.0, **kw)


def test_single_sustainability_swap():
    assert run([], [swap(1, .3)], {(1,): 2})['id'] == 's0'


def test_pair_when_neither_single_passes():
    got = run([cut(0)], [swap(1, .3)], {(0,): 2, (1,): 8, (0, 1): 2})
    assert (got['id'], got['n_changes']) == ('n1+s0', 2)


def test_same_line_never_paired():
    assert run([cut(1)], [swap(1, .05)], {(1,): 2}) is None


def test_nothing_passes_and_bad_values_dropped():
    assert run([], [swap(1, .3)], {(1,): 10}) is None
    assert run([], [swap(1, .3, {**GOOD, 'sodium_mg': None})], {(1,): 2}) is None


def test_missing_co2_factor():
    assert substitute([cut(0)], [], fake_evaluate({(0,): 2}), {0: (100, None)}, {}, lambda *a: None, 1.0, 1.0) is None


def test_merge_rule_label_is_not_nutrition_content():
    from recipe_wrangler.services.adaptation.comparison_store import _without_rules
    assert _without_rules({'source': {'merge_rule': 'efsa_value_if_present_else_native', 'dataset': 'nevo'}}) == {'source': {'dataset': 'nevo'}}


def test_one_goal_fix_for_a_recipe_cuts_co2_and_keeps_the_score():
    from recipe_wrangler.services.adaptation.combined import passes_one_goal as p
    a = dict(letter_before='A', letter_after='A', points_before=-2, points_after=-2, co2_before=1.0, co2_after=0.9, kcal_before=400, kcal_after=400)
    assert p(**a)
    assert not p(**{**a, 'points_after': -1}) and not p(**{**a, 'co2_after': 0.91}) and not p(**{**a, 'letter_after': 'B'})


def test_one_goal_fix_below_a_gains_points_and_does_not_raise_co2():
    from recipe_wrangler.services.adaptation.combined import passes_one_goal as p
    c = dict(letter_before='C', letter_after='C', points_before=8, points_after=7, co2_before=1.0, co2_after=1.0, kcal_before=400, kcal_after=400)
    assert p(**c)
    assert not p(**{**c, 'points_after': 8}) and not p(**{**c, 'co2_after': 1.01}) and not p(**{**c, 'kcal_after': 501})


def test_price_limit_judges_the_whole_change_set():
    both = {(1,): 2}
    assert run([], [swap(1, .3)], both, price_ok=lambda changes: True)['id'] == 's0'
    assert run([], [swap(1, .3)], both, price_ok=lambda changes: False) is None
    points = {(1,): 4, (0, 1): 1}  # the pair gains more, but is over the limit together
    assert run([cut(0)], [swap(1, .3)], points)['n_changes'] == 2
    assert run([cut(0)], [swap(1, .3)], points, price_ok=lambda changes: len(changes) == 1)['id'] == 's0'
