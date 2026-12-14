import pytest

from recipe_wrangler.services.adaptation.sustainability_adaptation import lentils_fit


@pytest.mark.parametrize('title,line,steps', [
    ('Chicken jalfrezi', '650g chicken, diced', 'Add the chicken'),
    ('Chicken in tomato sauce with rice', '2 chicken breast fillets', 'Chop the fillets into chunks'),
    ('Chicken and broccoli bake', '4 chicken breasts, cut into cubes', 'Add the chicken cubes'),
    ('Chicken risotto', '400 g chicken breast diced', 'Stir fry the chicken, add rice and stock'),
])
def test_meat_cut_small_in_a_cooked_dish(title, line, steps):
    assert lentils_fit(title, line, 'Chicken, for roasting', steps)


@pytest.mark.parametrize('title,line,steps', [
    ('Sweet chilli chicken wrap', '1 chicken breast, grilled and sliced', 'Spoon onto your wrap'),
    ('Chicken in barbecue sauce', '8 chicken thighs', 'Spoon sauce over the chicken'),
    ('Baked chicken with cheese and mustard', '4 chicken breasts', 'Roll one chicken breast in the mix'),
    ('Thai chilli chicken', '2 chicken breasts, cut into strips', 'Stir fry for 2 minutes'),
    ('Chicken paprikash', '900g chicken (chicken for roasting)', 'Brown the chicken pieces'),
])
def test_whole_sliced_or_stir_fried_meat_is_left_alone(title, line, steps):
    assert not lentils_fit(title, line, 'Chicken', steps)


def test_flavoured_yogurt_is_not_swapped_for_its_fruit():
    from recipe_wrangler.services.adaptation.sustainability_adaptation import loses_yogurt
    assert loses_yogurt('Yogurt, strawberry', '125g of strawberry yoghurt', 'Strawberries, raw')
    assert not loses_yogurt('Cream', '100ml cream', 'Strawberries, raw')
    assert not loses_yogurt('Creme fraiche', 'creme fraiche', 'Greek yogurt')
