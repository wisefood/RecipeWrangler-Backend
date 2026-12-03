from recipe_wrangler.matching.occurrence_facts import stated_fat_level


def test_stated_fat_level_reads_first_branch_only():
    # "X or Y" lines defer facet recovery (AMBIGUOUS); the qualifier must bind to the
    # named food's first branch, never a later option.
    assert stated_fat_level('milk', '½ cup nonfat or 1% milk') == 'fat_free'
    assert stated_fat_level('milk', '2 cups 1% or nonfat milk') == 'low'
    assert stated_fat_level('yogurt', '½ cup low-fat plain or vanilla yogurt') == 'low'
    assert stated_fat_level('sour cream', '¾ cup reduced-fat sour cream') == 'reduced'
    assert stated_fat_level('milk', '1 cup half-fat or whole milk') == 'reduced'


def test_stated_fat_level_never_borrows_from_later_option():
    assert stated_fat_level('mayonnaise', '¼ cup mayonnaise or light yogurt') is None
    assert stated_fat_level('milk', '1 cup milk or skim milk') is None


def test_stated_fat_level_plain_lines_give_none():
    assert stated_fat_level('milk', '1 cup milk') is None
    assert stated_fat_level('milk', '1 cup whole milk') is None
    # "97% fat-free" is fat free, not a 97% fat content
    assert stated_fat_level('mayonnaise', '⅓ cup 97% fat-free mayonnaise') == 'fat_free'
    # a numeric fat content without "free" is not a level
    assert stated_fat_level('cream', '1 cup 30% fat cream') is None
    # "light brown sugar" is a colour, not a fat level
    assert stated_fat_level('brown sugar', '2 teaspoons light brown sugar') is None


def test_lower_fat_yogurt_is_a_reviewed_record():
    from recipe_wrangler.matching.reviewed_aliases import REVIEWED_SELECTIONS, lower_fat_name
    assert lower_fat_name('yogurt', '½ cup low-fat plain or vanilla yogurt') == 'lower-fat yogurt'
    assert REVIEWED_SELECTIONS['lower-fat yogurt']['eu_food_id'] == 'cofid:12-379'
    # the qualifier must bind to the first alternative, not a later one
    assert lower_fat_name('mayonnaise or yogurt', '⅓ cup mayonnaise or low-fat plain yogurt') is None


def test_nonfat_yogurt_is_a_reviewed_record():
    # fat_free/skimmed lines are routed by runtime via 'nonfat <name>' in
    # REVIEWED_SELECTIONS (lower_fat_name deliberately ignores them)
    from recipe_wrangler.matching.reviewed_aliases import REVIEWED_SELECTIONS, lower_fat_name
    assert stated_fat_level('yogurt', '½ cup nonfat or low-fat plain yogurt') == 'fat_free'
    assert stated_fat_level('yogurt', '1 cup fat-free plain Greek yogurt') == 'fat_free'
    assert lower_fat_name('yogurt', '½ cup nonfat or low-fat plain yogurt') is None
    assert 'nonfat yogurt' in REVIEWED_SELECTIONS
    assert REVIEWED_SELECTIONS['nonfat yogurt']['eu_food_id'] == 'cofid:12-533'


def test_label_names_food_requires_full_name_containment():
    from recipe_wrangler.matching.runtime import _label_names_food
    # plain food name is named by a more specific fat-variant label
    assert _label_names_food('12% sour cream', 'sour cream')
    assert _label_names_food('Mayonnaise, reduced fat', 'mayonnaise')
    # but a multi-word name must appear whole: 'reduced-fat sour cream' is NOT
    # named by the dip label 'Dips, sour-cream based, reduced fat'
    assert not _label_names_food('Dips, sour-cream based, reduced fat', 'reduced-fat sour cream')
    assert not _label_names_food('Dips, sour-cream based, reduced fat', 'light sour cream')
    # a fat-variant label does not contain the qualifier either
    assert not _label_names_food('SOUR CREAM, 10-12% FAT', 'reduced-fat sour cream')
