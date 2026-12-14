"""Reviewed 2026-11-28: "pasta sauce" must not become dry pasta in any region.

In the irish region the top match for "pasta sauce" is a carbonara-type sauce record, and the
stated-state carbonara rule then rewrote the line to the dry-pasta record (1,538 kcal for 428 g
in Lentil bolognese 9440525325, vs 258 kcal in the other regions). A line that itself says
"sauce" is a sauce, and plain "pasta sauce" uses the plain pasta-sauce record in all regions.
"""
import pytest

from recipe_wrangler.matching.reviewed_aliases import REVIEWED_SELECTIONS, preferred_name, stated_state_name


def test_pasta_sauce_uses_the_plain_sauce_record_in_all_regions():
    for region in ('eu', 'irish', 'hungarian', 'slovenian'):
        assert preferred_name('pasta sauce', region) == 'pasta sauce'
    row = REVIEWED_SELECTIONS['pasta sauce']
    assert row['eu_food_id'] == 'efsa_iceland:1003'
    assert row['food_name'] == 'Sauce, pasta sauce'


def test_carbonara_rule_ignores_lines_that_say_sauce():
    assert stated_state_name('pasta sauce', '1 ½ cups pasta sauce or tomato soup concentrate',
                             'Sauce, pasta, carbonara type') is None
    # a plain pasta line landing on a carbonara record is still dry pasta
    assert stated_state_name('pasta', '500g pasta', 'Sauce, pasta, carbonara type') == 'dried pasta'
    assert stated_state_name('spaghetti', '400g spaghetti', 'Pasta, prepacked ready-meal') == 'dried pasta'


@pytest.mark.parametrize('name,original,matched', [
    ('pasta sauce', '1 ½ cups pasta sauce', 'Sauce, pasta sauce'),
    ('pasta sauce', '400g jar pasta sauce', 'Pasta, dry, regular, raw'),  # even if the match is dry pasta, a sauce line stays a sauce
    ('tomato sauce', '1 cup tomato sauce', 'Sauce, pasta, carbonara type'),
])
def test_sauce_lines_are_not_rewritten_to_dry_pasta(name, original, matched):
    assert stated_state_name(name, original, matched) != 'dried pasta'
