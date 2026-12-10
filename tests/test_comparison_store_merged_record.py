import pytest

from recipe_wrangler.services.adaptation import comparison_store as cs


def _row(rule):
    blank = {"label": "Salt", "source_key": "eu", "native_id": "ciqual:1", "source": {"merge_rule": rule}, "values_per_100g": {"sodium_mg": 39100.0}}
    return {"release_id": "r", "collection": "nutritional_ingredients_eu", "candidate_id": "ciqual:1", "native_id": "ciqual:1",
            "candidate": {"id": "ciqual:1", "document": "Salt"}, "nutrient_row": {}, "annotation": blank}


def test_merged_record_takes_missing_value_from_the_release(monkeypatch):
    monkeypatch.setattr(cs, "source_anatomy", lambda a: a)
    monkeypatch.setattr(cs, "native_values", lambda row: {"sodium_mg": None})
    with pytest.raises(cs.ComparisonLoadError, match="released_nutrient_values_mismatch"):
        cs._composition(_row(None))
    try:
        cs._composition(_row("efsa_value_if_present_else_native"))
    except cs.ComparisonLoadError as error:
        assert error.reason != "released_nutrient_values_mismatch"
