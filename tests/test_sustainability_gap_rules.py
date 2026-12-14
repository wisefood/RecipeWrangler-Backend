import pytest

from recipe_wrangler.tools import sustainability_factors as F


def test_every_gap_rule_points_to_a_record_or_average():
    for _, key, _ in F.GAP_RULES:
        assert key[4:] in F.role_averages() if key.startswith('avg:') else key in F._REFS, key


@pytest.mark.parametrize('name,record', [
    ('baby bok choy', 'chinese cabbage nappa cabbage or bok choy raw'), ('hoki fillets', 'blue grenadier raw'),
    ('corn chips', 'corn chips or tortilla chips'), ('coconut water', 'coconut water'), ('soda water', 'tap water'),
    ('mixed salad greens', 'green salad raw without seasoning'),
])
def test_gap_names_get_a_factor(name, record):
    assert F.factor_for(name)[2] == record


def test_gap_rules_do_not_change_existing_matches_or_score_composites():
    assert F.factor_for('beef stew meat')[2].startswith('beef ')
    assert F.factor_for('potica dough')[0] is None
    assert F.factor_for('cider vinegar')[2] != 'Cider'


def test_ready_products_are_estimates():
    assert F.factor_for('condensed cream of mushroom soup')[1:] == ('estimate', 'Soup, mushrooms, prepacked')
    assert F.factor_for('pizza bases')[1] == 'estimate'
