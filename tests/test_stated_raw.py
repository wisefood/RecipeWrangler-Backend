"""A line ending in ", raw" states the state even when the rest of the line cannot be attributed."""
from recipe_wrangler.matching.occurrence_facts import recover_occurrence_facts


def annotate(text):
    # The line's food is not confirmed as the parsed one, so recovery defers.
    food = "beef" if text == "beef" else "eye of round"
    return {"main_ingredient": food, "foods": [food], "qualifiers": {},
            "facets": {"preparation_state": None, "processes": []}}


def test_trailing_raw_is_kept():
    facts = recover_occurrence_facts("beef", "Beef, eye of round, all grades, raw", annotate)
    assert facts["facets"]["preparation_state"] == "raw"


def test_other_lines_are_unchanged():
    for line in ("beef, diced", "beef, raw or cooked", "raw beef mince"):
        facts = recover_occurrence_facts("beef", line, annotate)
        assert facts["facets"]["preparation_state"] is None


def test_cooked_as_its_own_field_is_kept():
    for line in ("beef, with added solution, cooked, roasted", "beef, cooked",
                 "beef, cooked and shredded", "beef, cooked (leftover is fine)"):
        facts = recover_occurrence_facts("beef", line, annotate)
        assert facts["facets"]["preparation_state"] == "cooked", line


def test_cooked_belonging_to_something_else_is_ignored():
    for line in ("beef with cooked rice", "beef, cooked rice to serve", "beef, cooked, with raw onion",
                 "beef, cooked or raw", "beef (100g, cooked)", "beef, uncooked"):
        facts = recover_occurrence_facts("beef", line, annotate)
        assert facts["facets"]["preparation_state"] != "cooked", line
