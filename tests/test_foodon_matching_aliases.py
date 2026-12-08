import pytest

from recipe_wrangler.utils.foodon_matching import (
    keep_food_groups,
    match_ingredient_to_foodon,
    normalize_foodon_label,
)


def test_normalize_foodon_label_singularizes_peaches() -> None:
    assert normalize_foodon_label("peaches") == "peach"


def test_reviewed_firm_tofu_alias_precedes_embedding() -> None:
    assert match_ingredient_to_foodon("firm tofu", {}) == (
        "FOODON_00005540",
        "reviewed_exact_alias",
        1.0,
        False,
    )


def test_reviewed_mixed_vegetables_alias_precedes_embedding() -> None:
    assert match_ingredient_to_foodon("mixed vegetables", {}) == (
        "FOODON_00002683",
        "reviewed_exact_alias",
        1.0,
        False,
    )


@pytest.mark.parametrize(
    ("name", "foodon_id", "method"),
    [
        ("fat-free plain yogurt", "FOODON_00001014", "reviewed_food_family_alias"),
        ("reduced-fat mozzarella", "FOODON_03303578", "reviewed_food_family_alias"),
        ("crumbled reduced-fat feta", "FOODON_00001256", "reviewed_food_family_alias"),
        ("1% low-fat milk", "FOODON_00001256", "reviewed_food_family_alias"),
        ("mixed salad greens", "FOODON_03310789", "reviewed_food_family_alias"),
        ("baby carrots", "FOODON_00001261", "reviewed_broad_group_alias"),
        ("fresh apricots", "FOODON_03315615", "reviewed_broad_group_alias"),
        ("whole wheat flour tortillas", "FOODON_00001709", "reviewed_broad_group_alias"),
    ],
)
def test_reviewed_family_aliases_precede_embedding(
    monkeypatch, name, foodon_id, method
) -> None:
    monkeypatch.setattr(
        "recipe_wrangler.utils.foodon_matching.match_embedding",
        lambda *_args, **_kwargs: pytest.fail("embedding should not be called"),
    )
    monkeypatch.setattr(
        "recipe_wrangler.utils.foodon_matching.query_vector_collection", lambda *_args: []
    )

    result = match_ingredient_to_foodon(name, {})

    assert result is not None
    assert result[0] == foodon_id
    assert result[1] == method


@pytest.mark.parametrize(
    ("name", "label", "expected"),
    [
        ("ground beef", "beef (ground)", "FOODON_X"),
        ("cooked rice", "rice (cooked)", "FOODON_X"),
        ("ground beef", "ground beef (canned)", "FOODON_00001006"),  # unstated form
        ("flour tortillas", "tortilla flour", "FOODON_00001709"),  # another food
        ("brown rice", "rice", "FOODON_00001709"),  # drops a word
    ],
)
def test_class_with_the_same_words_beats_a_broad_group(monkeypatch, name, label, expected) -> None:
    monkeypatch.setattr(
        "recipe_wrangler.utils.foodon_matching.query_vector_collection",
        lambda *_args: [{"id": "FOODON_X", "metadata": {"label": label}}],
    )
    assert match_ingredient_to_foodon(name, {})[0] == expected


@pytest.mark.parametrize(("new_ancestors", "kept"), [(["FOODON_X"], False), (["FOODON_X", "FOODON_00001261"], True)])
def test_same_words_class_may_not_drop_a_food_group(new_ancestors, kept) -> None:
    class Session:
        def run(self, _query, id):
            ids = new_ancestors if id == "FOODON_X" else [id]
            return [{"id": found, "distance": 1} for found in ids]

    hit = keep_food_groups(Session(), "frozen peas", ("FOODON_X", "same_words", 1.0, False))
    assert hit[0] == ("FOODON_X" if kept else "FOODON_00001261")
