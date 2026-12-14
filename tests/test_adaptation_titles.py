import pytest

from recipe_wrangler.services.adaptation import combined_live
from recipe_wrangler.services.adaptation.nutrition_adaptation_llm import retitle


def change(source, matched, new, **extra):
    return dict(operation='SWAP_FOOD', category='co2_swap', source_line=source, matched_label=matched, candidate_label=new, **extra)


@pytest.mark.parametrize('title,swap,expected', [
    ('Leftover lamb curry', change('450g of stewing lamb', 'Lamb leg raw', 'chicken'), 'Leftover chicken curry'),
    ('Beef stroganoff', change('150g of lean beef', 'Beef raw', 'chicken'), 'Chicken stroganoff'),
    ('Savoury minced beef potato', change('110g of lean minced beef', 'Minced beef lean raw', 'chicken mince'), 'Savoury minced chicken potato'),
    ('Tuna pasta bake', change('2 tins of tuna in brine', 'Tuna canned in brine', 'tinned sardines'), 'Sardine pasta bake'),
    ('Penne with tuna, tomato', change('300g tuna canned in brine', 'Tuna canned in brine', 'tinned sardines'), 'Penne with sardines, tomato'),
    ('Meatballs', change('450g of lean minced beef', 'Minced beef lean raw', 'chicken mince'), 'Meatballs'),
    ('Buttery beef pie', change('50g butter', 'Butter', 'margarine'), 'Buttery beef pie'),
])
def test_the_dish_is_renamed_only_when_its_meat_or_fish_changes(title, swap, expected):
    assert retitle(title, [swap]) == expected


def test_a_part_swap_keeps_the_name():
    assert retitle('Beef chilli', [change('500g beef', 'Beef raw', 'lentils', half_lentils=True)]) == 'Beef chilli'


def test_a_combined_swap_row_carries_the_new_title():
    best = {'changes': [change('450g of stewing lamb', 'Lamb leg raw', 'chicken', position=0, weight_before_g=450, weight_after_g=450)],
            'grade_before': 'B', 'grade_after': 'A', 'points_gained': 1, 'co2_change_pct': -88.0, 'kcal_change': -35.0, 'goal': 'both'}
    row = combined_live.build_row('r1', 'IE', 'Leftover lamb curry', {0: '450g of stewing lamb'}, [], best)
    assert (row['original']['title'], row['adapted']['title']) == ('Leftover lamb curry', 'Leftover chicken curry')
