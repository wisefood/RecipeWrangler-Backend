"""Reviewed 2026-11-28 (owner: conservative rule — over-warning is safe, a wrong
"no allergen" is not): umbrella and generic words now count as `contains`, not
`possible`, for the allergens they imply. Search exclusion removes only `contains`.
"""
import pytest

from recipe_wrangler.repositories.neo4j_recipes import _allergen_keyword_evidence
from recipe_wrangler.utils.food_ontology import ALLERGEN_DETECTION_RULES, ALLERGEN_POSSIBLE_KEYWORDS


@pytest.mark.parametrize('name,allergen', [
    ('seafood mix', 'crustacean_shellfish'),
    ('seafood', 'molluscs'),
    ('seafood', 'fish'),
    ('shellfish', 'crustacean_shellfish'),
    ('shellfish', 'molluscs'),
    ('breakfast cereal', 'gluten'),
    ('mixed seeds', 'sesame'),
    ('chicken stock', 'celery'),
    ('chicken stock', 'milk'),
    ('vegetable stock', 'egg'),
    ('vegetable broth', 'gluten'),
    ('stock concentrate', 'celery'),
    ('worcestershire sauce', 'fish'),
    ('pesto', 'tree_nut'),
    ('pesto', 'milk'),
    ('dried apricots', 'sulphites'),
    ('mirin', 'sulphites'),
    ('soy sauce', 'gluten'),
    ('tortilla wrap', 'wheat'),
])
def test_umbrella_words_are_contains(name, allergen):
    hits, presence = _allergen_keyword_evidence(name, allergen)
    assert hits, (name, allergen)
    assert presence == 'contains', (name, allergen, presence)


def test_promoted_words_left_the_possible_list():
    possible = {a: set(ws) for a, ws in ALLERGEN_POSSIBLE_KEYWORDS.items()}
    for word in ('stock', 'broth', 'soy sauce', 'tortilla', 'pesto', 'caesar dressing',
                 'hummus', 'mirin', 'raisins', 'seafood', 'shellfish', 'cereal', 'seeds'):
        for allergen, words in possible.items():
            assert word not in words
    for allergen, words in (('crustacean_shellfish', ['seafood', 'shellfish']),
                            ('molluscs', ['seafood', 'shellfish']),
                            ('fish', ['seafood', 'worcestershire']),
                            ('gluten', ['cereal', 'stock', 'broth']),
                            ('celery', ['stock', 'broth']),
                            ('sesame', ['seeds'])):
        for w in words:
            assert w in ALLERGEN_DETECTION_RULES[allergen]['keywords']


def test_genuinely_uncertain_words_stay_possible():
    # dark chocolate and spreads may or may not contain milk: warned, not excluded
    hits, presence = _allergen_keyword_evidence('dark chocolate', 'milk')
    assert presence == 'possible'
