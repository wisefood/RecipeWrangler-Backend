"""A line that only says a food has no salt or sugar is never the salt or sugar line."""
import pytest

from recipe_wrangler.tools import parse_recipe_tool as parser


def entry(name, measurement="1.0 teaspoon"):
    return {"name": name, "measurement": measurement, "display": measurement, "note": ""}


@pytest.mark.parametrize(("other", "word"), [
    ("1 cup tomato sauce, canned, no salt added", "salt"),
    ("4 tablespoon butter, without salt", "salt"),
    ("2 1/2 cup tomato puree, without salt added", "salt"),
    ("1 cup peaches, canned, no sugar added", "sugar"),
    ("1 cup applesauce, without added sugar", "sugar"),
])
@pytest.mark.parametrize("extra", [[], [entry("saffron")]])  # saffron has no line: forces the fallback pairing
def test_entry_takes_its_own_line(other, word, extra):
    own = f"2 teaspoon {word}"
    food = other.split(",")[0].split(" ", 2)[2]
    entries = [entry(food, "1.0 cup"), entry(word, "2.0 teaspoon"), *extra]
    assert parser._assign_lines_to_entries(entries, [other, own])[:2] == [other, own]
    parser._apply_deterministic_overrides(entries, [other, own])
    assert entries[1]["measurement"] == "2.0 teaspoon"


def test_salt_free_line_still_binds_its_own_food():
    lines = ["4 tablespoon butter, without salt", "1 cup unsalted stock", "Salt, pepper"]
    entries = [entry("butter, without salt"), entry("unsalted stock"), entry("salt"), entry("pepper")]
    assert parser._assign_lines_to_entries(entries, lines) == [*lines, lines[2]]


def test_no_salt_added_line_does_not_ask_for_salt():
    assert parser.drop_phantom_seasoning([entry("salt")], ["1 cup tomato sauce, no salt added"]) == []


def test_fallback_pairing_ignores_no_salt_added():
    lines = ["1 cup marinara, no salt added", "2 teaspoon salt"]
    entries = [entry("pasta sauce"), entry("salt"), entry("saffron")]  # unpaired names force the fallback
    assert parser._assign_lines_to_entries(entries, lines)[1] == lines[1]
