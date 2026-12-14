"""Plants named after an animal are not that animal's meat."""
import pytest

from recipe_wrangler.matching.source_suitability import unsupported_specialist_part


@pytest.mark.parametrize("query,label,blocked", [
    ("lamb", "lambs quarters, cooked, boiled, drained, with salt", True),
    ("lamb mince", "Lamb's lettuce, raw", True),
    ("lambs lettuce", "lamb, leg, raw", True),
    ("lambs lettuce", "Lamb's lettuce, raw", False),
    ("lambs lettuce", "corn salad, raw", False),
    ("lamb", "lamb, leg, raw", False),
])
def test_plant_is_not_lamb(query, label, blocked):
    assert unsupported_specialist_part(query, label) is blocked
