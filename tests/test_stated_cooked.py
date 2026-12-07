"""Words other than "cooked" that state a cooked food."""
import pytest

from recipe_wrangler.matching.runtime import build_annotator

annotate = build_annotator().annotate


@pytest.mark.parametrize("line", ["rotisserie chicken", "barbecued chicken",
                                  "chicken, broiler, rotisserie, bbq, breast, meat and skin"])
def test_rotisserie_and_barbecued_are_cooked(line):
    assert annotate(line)["facets"]["preparation_state"] == "cooked"


@pytest.mark.parametrize("line", ["rotisserie seasoning", "rotisserie chicken seasoning",
                                  "barbecue sauce", "bbq chicken seasoning", "chicken, raw"])
def test_flavour_names_are_not_cooked(line):
    assert annotate(line)["facets"]["preparation_state"] != "cooked"
