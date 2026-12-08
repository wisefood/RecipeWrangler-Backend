import pytest

from recipe_wrangler.matching.runtime import other_number


@pytest.mark.parametrize(("name", "expected"), [
    ("chive", "chives"), ("chicken thighs", "chicken thigh"), ("tomatoes", "tomato"),
    ("strawberries", "strawberry"), ("cherry", "cherries"), ("hummus", None), ("watercress", None),
])
def test_other_number(name, expected):
    assert other_number(name) == expected
