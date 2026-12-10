import pytest

from recipe_wrangler.matching.norwegian_portions import piece_grams
from recipe_wrangler.matching.quantities import effective_quantity, valid_quantity_adjustment
from recipe_wrangler.matching.reviewed_aliases import BLOCKED_RECORDS, REVIEWED_SELECTIONS, preferred_name


@pytest.mark.parametrize('line,grams', [
    ('4 large apples', 660), ('1 medium banana', 120), ('2 medium courgettes', 570), ('2 red onions, peeled and quartered', 320),
    ('8 ripe tomatoes, chopped', 760), ('2 skinless and boneless chicken fillets', 260), ('1 orange pepper, sliced', 145),
    ('⅓ of a head of broccoli', 395 / 3), ('16 cherry tomatoes', 240), ('½ ripe lemon', 40),
])
def test_counted_pieces_take_norwegian_weights(line, grams):
    assert piece_grams(line) == pytest.approx(grams)


@pytest.mark.parametrize('line', [
    '2 large aubergines', '4 large, ripe tomatoes', '2 small courgettes', '2 spring onions', '1 sweet potato', '1 chilli pepper, sliced', '12 green onions (trimmed)', '6 banana (large) shallots, quartered', '4 cod fillets (4 ounces each)', '6 medium potatoes',
    '1 tablespoon tomato puree', '1 lemon, juiced', '100g tomatoes', '1 glass orange juice', '4 chicken thighs',
    '1 small carrot (about 60 g), peeled', '1 x 400g tin of tomatoes', 'Black pepper to taste', '2 baking potatoes',
])
def test_other_lines_keep_their_weight(line):
    assert piece_grams(line) is None


def _quantity(weight):
    return {'original_weight_g': weight, 'weight_g': weight, 'quantity_evidence': None,
            'quantity_status': 'retained_input_quantity_unverified'}


def test_only_irish_uses_norwegian_pieces():
    assert effective_quantity(_quantity(983), '4 large apples', region='irish')['weight_g'] == 660
    assert effective_quantity(_quantity(983), '4 large apples', region='eu')['weight_g'] == 983


def test_adjusted_irish_line_still_validates():
    detail = {'ingredient': 'apples', 'original_ingredient_text': '4 large apples', 'source': 'irish',
              'matched_nutritional_ingredient': 'Apples', **effective_quantity(_quantity(983), '4 large apples', region='irish')}
    assert valid_quantity_adjustment(detail)


def test_stated_about_weight_of_one_piece_wins():
    assert effective_quantity(_quantity(39.65), '1 small carrot (about 60 g), peeled')['weight_g'] == 60
    assert effective_quantity(_quantity(650), '4 medium leeks (about 650 g)')['weight_g'] == 650


@pytest.mark.parametrize('name,line,key', [
    ('lean minced beef', '450g / 1lb lean minced beef', 'lean beef mince'),
    ('loin of lamb', '450g / 16 oz. loin of lamb, trimmed and diced', 'trimmed lamb loin'),
    ('rashers', '2 lean rashers, sliced thinly', 'lean rashers'),
    ('mixed herbs', '½ tsp dried mixed herbs', 'dried mixed herbs'),
    ('salmon fillets', '400g / 14 oz. of salmon fillets', 'irish salmon fillet'),
    ('basmati rice', '240g / 8½oz. of basmati rice', 'irish basmati rice'),
    ('lean beef', '150g / 5oz. of lean beef, cut into thin strips', 'irish lean beef'),
    ('self-raising flour', '225g self-raising flour', 'irish self-raising flour'),
    ('wholemeal bread', '2 slices of wholemeal bread', 'irish wholemeal bread'),
    ('fish', '350g cooked white flaked fish, like cod or whiting', 'irish cooked white fish'),
])
def test_irish_line_wording_selects_reviewed_record(name, line, key):
    assert preferred_name(name, 'irish', line) == key and key in REVIEWED_SELECTIONS
    assert preferred_name(name, 'usda', line) is None


def test_cooked_chicken_leaves_the_salted_frozen_product_only():
    line = '350g cooked chicken'
    assert preferred_name('cooked chicken', 'irish', line, 'Chicken fillet cooked w/o skin frozen product') == 'cooked chicken breast'
    assert preferred_name('cooked chicken', 'irish', line, 'Chicken, meat, average, roasted') is None


@pytest.mark.parametrize('line,key', [('850ml vegetable stock', 'average vegetable stock'),
                                      ('330g homemade vegetable stock', 'low salt stock')])
def test_vegetable_stock_does_not_use_the_finnish_bouillon(line, key):
    assert preferred_name('vegetable stock', 'irish', line) == key and key in REVIEWED_SELECTIONS
    assert 'fineli:29026' in BLOCKED_RECORDS


@pytest.mark.parametrize('line,weight,grams', [
    ('1 chicken stock cube dissolved in 150ml of boiling water', 10, 5.9), ('½ vegetable stock cube', 5, 2.95),
    ('0.25 vegetable stock cube', 2.5, 1.475), ('1 beef stock cube', 10, 5.9), ('2 stock cubes', 20, 11.8),
    ('1 low-salt vegetable stock cube', 10, 10), ('½ chicken stock cube (reduced sodium)', 5, 5), ('1 stock cube', 6, 6),
])
def test_irish_ordinary_stock_cube_weighs_5_9_grams(line, weight, grams):
    assert effective_quantity(_quantity(weight), line, region='irish')['weight_g'] == pytest.approx(grams)
    assert effective_quantity(_quantity(weight), line, region='eu')['weight_g'] == weight


@pytest.mark.parametrize('name,line', [
    ('salmon', '200g smoked salmon fillet'),
    ('basmati rice', '250g cooked basmati rice'),
    ('lean beef', '400g lean beef mince'),
    ('wholemeal bread', '2 slices wholemeal bread, toasted'),
    ('fish', '350g cooked smoked white fish'),
    ('fish', '4 white fish fillets'),
    ('fish', '120g cooked fish (salmon or white fish), hot or cold'),
])
def test_irish_uk_record_rules_stay_narrow(name, line):
    assert not (preferred_name(name, 'irish', line) or '').startswith('irish ')
