import pytest

from recipe_wrangler.utils import weigh_calculation_usda_ as w


def row(name, grams, usda_id="1"):
    return {"food_name": name, "usda_id": usda_id, "portions": [{"portion_desc": "cup", "amount": 1.0, "grams": grams}]}


def cup(monkeypatch, name, rows):
    monkeypatch.setattr(w, "_weight_rows", lambda _path: rows)
    match = w.find_weight_match_by_name(name=name, unit="cup")
    return match and match["food_name"]


@pytest.mark.parametrize("name, wrong, right", [
    ("corn", "Corn bran, crude", "Corn, sweet, white, raw"),
    ("sweet potato", "Sweet potato leaves, raw", "Sweet potato, raw, unprepared"),
])
def test_unwritten_plant_part_is_not_the_food(monkeypatch, name, wrong, right):
    assert cup(monkeypatch, name, [row(wrong, 35.0), row(right, 133.0)]) == right


def test_written_plant_part_still_matches(monkeypatch):
    assert cup(monkeypatch, "corn bran", [row("Corn bran, crude", 76.0)]) == "Corn bran, crude"


def test_cooked_form_is_not_assumed_when_no_state_is_written(monkeypatch):
    rows = [row("Sweet potato, cooked, boiled", 328.0), row("Sweet potato, raw, unprepared", 133.0)]
    assert cup(monkeypatch, "sweet potato", rows) == "Sweet potato, raw, unprepared"
    assert cup(monkeypatch, "boiled sweet potato", [row("Sweet potato, boiled", 328.0)]) == "Sweet potato, boiled"


def test_cooked_form_stays_the_default_for_non_vegetables(monkeypatch):
    rows = [row("Turkey, cooked, chopped", 140.0), row("Turkey, ground, raw, from whole bird", 81.0)]
    assert cup(monkeypatch, "turkey", rows) == "Turkey, cooked, chopped"


def test_ready_to_eat_oat_cereal_is_not_weighed_as_rolled_oats():
    from recipe_wrangler.tools import ingredient_weight_tool as tool
    first = lambda name: next(grams for pattern, grams, _ in tool._REVIEWED_CUP_GRAMS if pattern.search(name))
    assert first("toasted oat cereal") == 30.0
    assert first("rolled oats") == 81.0
