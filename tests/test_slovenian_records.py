import pytest

from recipe_wrangler.matching.reviewed_aliases import REVIEWED_SELECTIONS, preferred_name


@pytest.mark.parametrize('name, original, expected', [
    ('Cheese', '400g Cheese, cottage, nonfat', 'slovenian defatted curd cheese'),
])
def test_slovenian_line_selects_national_record(name, original, expected):
    assert preferred_name(name, 'slovenian', original) == expected
    assert expected in REVIEWED_SELECTIONS


@pytest.mark.parametrize('name, original', [
    ('Broth or stock, beef, dehydrated and reconstituted', '1500g Broth or stock, beef, dehydrated and reconstituted'),
    ('Olive', '35g Olive, green, in brine'),
    ('cottage cheese', '1 cup nonfat cottage cheese'),
    ('Cheese', '600g Cheese, cottage, 40% fat in dry matter'),
])
def test_slovenian_rules_stay_narrow(name, original):
    assert preferred_name(name, 'slovenian', original) is None


def test_slovenian_rules_do_not_reach_other_regions():
    assert preferred_name('Cheese', 'eu', '400g Cheese, cottage, nonfat') is None


def test_defatted_label_satisfies_a_fat_free_request():
    from recipe_wrangler.matching.reviewed_aliases import reviewed_record_compatible
    assert reviewed_record_compatible('slovenian defatted curd cheese', '400g skimmed curd cheese', {'label': 'Curd defatted'})
