import pytest

from recipe_wrangler.matching.runtime import MatchingEngine
from recipe_wrangler.tools import ingredient_weight_tool as w
from recipe_wrangler.tools.nutrition_match import same_food_name
from recipe_wrangler.tools.parse_recipe_tool import restore_database_name


@pytest.mark.parametrize("name, expected", [
    ("chocolate chips", "chocolate chips"),
    ("semi-sweet chocolate baking chips", "semisweet chocolate baking chips"),
    ("dark chocolate chips", "dark chocolate"),
    ("white chocolate morsels", "white chocolate"),
    ("chocolate chip cookies", "chocolate chip cookies"),
    ("chocolate chip ice cream", "chocolate chip ice cream"),
    ("red or cayenne pepper", "cayenne pepper"),
    ("red or green pepper", "red or green pepper"),
    ("non-fat yogurt", "nonfat yogurt"),
])
def test_same_food_name(name, expected):
    assert same_food_name(name) == expected


@pytest.mark.parametrize("name, line, expected", [
    ("egg substitute", "1 cup egg substitute, powder", "egg substitute powder"),
    ("parmesan cheese", "8 ounce cheese, parmesan, hard", "hard parmesan cheese"),
    ("chicken", "2 pound chicken, broiler or fryers, breast, skinless", "chicken breast"),
    ("pork", "3 pound pork, fresh, loin, tenderloin, separable lean only", "pork tenderloin"),
])
def test_deciding_word_is_kept(name, line, expected):
    assert restore_database_name(name, line) == expected


@pytest.mark.parametrize("name, line", [
    ("salt", "Salt, white pepper"),
    ("salt", "6 g salt, white"),
    ("sour cream", "1 cup sour cream, non-fat"),
    ("sugar", "8 g sugar, white"),
    ("chicken breast", "2 chicken, breast"),
    ("pepper", "salt, pepper, powder"),
])
def test_word_is_not_added(name, line):
    assert restore_database_name(name, line) is None


def test_volume_uses_an_exact_survey_food_only_when_nothing_else_fits(monkeypatch):
    def fake(name, unit, allow_unlinked=False, **_):
        if not allow_unlinked:
            return None
        return {"food_name": "Zzkraut", "usda_id": None, "portion": {"grams_per_unit": 140.0, "portion_desc": "cup"}}

    monkeypatch.setattr(w, "find_weight_match_by_name", fake)
    assert w._reference_weight_fallback("zzkraut", "2", "cup")[0] == pytest.approx(280)
    other = w._reference_weight_fallback("zzkraut soup base", "2", "cup")
    assert other is None or other[0] != pytest.approx(280)


@pytest.mark.parametrize("found, asked", [(None, ["chocolate chips", "semisweet chocolate"]), ({"id": 1}, ["chocolate chips"])])
def test_chocolate_chips_fall_back_to_semisweet_only_when_nothing_matches(found, asked):
    engine, seen = object.__new__(MatchingEngine), []

    def fake(name, region, original=""):
        seen.append(name)
        return {"decision": {"match": found if name == "chocolate chips" else {"id": 2}}}

    engine._resolve = fake
    engine.resolve("chocolate chips", "eu")
    assert seen == asked


@pytest.mark.parametrize("name, line, expected", [
    ("yogurt", "1/2 cup yogurt, vanilla, non-fat", "vanilla yogurt"),
    ("ice cream", "1 quart ice creams, vanilla", "vanilla ice cream"),
])
def test_flavour_word_is_kept(name, line, expected):
    assert restore_database_name(name, line) == expected


def test_flavour_word_in_a_list_is_not_added():
    assert restore_database_name("salt", "Salt, pepper, vanilla") is None
