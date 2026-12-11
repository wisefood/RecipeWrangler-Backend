import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "pfoodreq_ingest",
    Path(__file__).resolve().parents[1] / "experiments/paper2/pfoodreq/ingest.py",
)
ingest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ingest)


def _dish(uri, title, ingredient):
    neighbors = {key: ["1.0"] for key in ingest.NUTRIENTS}
    neighbors["contains_ingredients"] = [{"i": {"name": [ingredient]}}]
    return {uri: {"name": [title], "neighbors": neighbors}}


def test_later_same_title_recipe_wins_within_a_tag_only():
    first, second = _dish("r1", "Tacos", "cod"), _dish("r2", "Tacos", "mahi")
    kg = {
        "kb/tag/baja": {"neighbors": {"tagged_dishes": [first, second]}},
        "kb/tag/cod": {"neighbors": {"tagged_dishes": [first]}},
    }

    docs = {d["id"]: d for d in ingest.build_docs(kg)}

    assert docs["r1"]["foodkg_tags"] == ["cod"]
    assert docs["r2"]["foodkg_tags"] == ["baja"]
    assert docs["r2"]["ingredient_names"] == ["mahi"]
    assert docs["r2"]["fat"] == 3.0
