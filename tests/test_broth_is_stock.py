from collections import defaultdict

from recipe_wrangler.matching.hybrid import assess_compatibility


def rules(left, right):
    annotate = lambda identity: defaultdict(list, main_ingredient=identity, facets=defaultdict(list, derived_substance=None, qualifiers={}))
    return {r["rule_id"]: r["relation"] for r in assess_compatibility(annotate(left), annotate(right)).rules}


def test_broth_and_stock_are_one_product():
    assert rules("chicken broth", "chicken stock")["identity.distinct_products"] == "needs_review"
    assert rules("chicken broth", "chicken")["identity.distinct_products"] == "reject"
