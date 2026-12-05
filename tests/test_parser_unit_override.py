"""When the source number is put back, the model's converted unit must not stay."""
import pytest

from recipe_wrangler.tools.parse_recipe_tool import _apply_deterministic_overrides


@pytest.mark.parametrize(("line", "model", "expected"), [
    ("1/2 pint cream, sour, cultured", "1.0 cup", "0.5 pint"),
    ("1 pint milk", "473.0 ml", "1.0 pint"),
    ("1 1/2 quarts chicken stock", "6.0 cups", "1.5 quarts"),
    # same unit: only the number is corrected, the model's spelling stays
    ("4 tablespoons butter", "2.0 tbsp", "4.0 tbsp"),
    # glued units are not read from the line
    ("800g potatoes", "400.0 g", "800.0 g"),
    # a converted weight unit must not stay on the line's number
    ("1 pound cheese", "16.0 oz", "1.0 pound"),
    ("2 lbs beef", "32.0 oz", "2.0 lbs"),
    ("8 ounces beef", "4.0 oz", "8.0 oz"),
    ("3 pounds beef", "2.0 lb", "3.0 lb"),
])
def test_override_keeps_number_and_unit_together(line, model, expected):
    entries = [{"name": line.split()[-1], "measurement": model, "display": model, "note": ""}]
    _apply_deterministic_overrides(entries, [line])
    assert entries[0]["measurement"] == expected
