from unittest.mock import MagicMock

from recipe_wrangler.catalog.nutrition import _public_cost_facet
from recipe_wrangler.repositories import neo4j_recipes

FACETS = [{"region": "IE", "status": "classified", "category": "high", "category_code": 3, "priced_weight_coverage": 0.5},
          {"region": "EU", "status": "classified", "category": "low", "category_code": 1, "priced_weight_coverage": 0.8}]
DEBUG = {"profiling": {"cost_profile": {"cost_facet": FACETS}}}


def test_search_reads_cost_from_the_pipeline_trace() -> None:
    assert [f["region"] for f in _public_cost_facet(DEBUG)] == ["IE", "EU"]


def test_main_cost_category_comes_from_the_eu_facet(monkeypatch) -> None:
    driver = MagicMock()
    monkeypatch.setattr(neo4j_recipes, "driver", driver)
    neo4j_recipes.set_recipe_cost("r1", DEBUG)
    params = driver.session().__enter__().run.call_args.args[1]
    assert params == {"id": "r1", "category": "low", "code": 1, "status": "classified", "coverage": 0.8}
