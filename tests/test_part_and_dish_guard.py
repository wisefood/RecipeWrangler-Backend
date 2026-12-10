"""A whole egg is not its white or yolk; a plain food is not a soup made from it."""
import pytest

from recipe_wrangler.matching.source_suitability import unsupported_specialist_part


@pytest.mark.parametrize("query,label,blocked", [
    ("egg", "Egg white, cooked", True),
    ("eggs", "Eggs, chicken, yolk, raw", True),
    ("egg whites", "Egg white, cooked", False),
    ("egg yolk", "Egg yolk, cooked", False),
    ("eggs", "Egg, chicken, boiled", False),
    ("egg noodles", "Noodles, egg white, cooked", False),
    ("kumara sweet-potato", "SWEET POTATO SOUP", True),
    ("tomato soup", "TOMATO SOUP", False),
    ("cream of mushroom", "Mushroom soup, canned", False),
    ("gazpacho", "Soup, gazpacho", False),
])
def test_guard(query, label, blocked):
    assert unsupported_specialist_part(query, label) is blocked
