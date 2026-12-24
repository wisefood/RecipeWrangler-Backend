"""v2 catalog search: filters may only name fields the caller may see (RW-11).

`fq` goes into Elasticsearch's `query_string`, which accepts any field. The
redacted `creator` (a Keycloak subject) could be filtered on by anyone:
`creator:3f*` with limit 0 returned a count, and narrowing the prefix one
character at a time recovered the full id of any user-created recipe's author.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.api import assertion
from recipe_wrangler.api.routers import catalog as C
from recipe_wrangler.api.routers import generic

EXPERT = {"X-User-Sub": "e-1", "X-User-Roles": "expert"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv(assertion.SECRET_ENV, raising=False)
    searches = []

    class FakeEntity:
        alias = "recipes"

        def search(self, **kwargs):
            searches.append(kwargs)
            return {"results": [], "total": 0, "facets": {}}

    monkeypatch.setattr(C, "recipe_entity", lambda: FakeEntity())
    monkeypatch.setattr(C, "report_search", lambda **kw: None)
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(C.router)
    with TestClient(app) as test_client:
        test_client.searches = searches
        yield test_client


@pytest.mark.parametrize("fq", [
    "creator:3f*",
    "_exists_:creator",
    "crea*:3f*",
    "*:3f*",
    "status:active AND creator:abc",
    "(source:myplate) OR (creator:abc)",
    "not_a_field:x",
])
def test_a_member_cannot_filter_on_hidden_or_unknown_fields(client, fq):
    response = client.post("/api/v2/recipes/search", json={"fq": [fq], "limit": 0})
    assert response.status_code == 422, response.text
    assert client.searches == []


@pytest.mark.parametrize("fq", [
    'recipe_id:"abc-123"',
    'source:"myplate"',
    '(collection_urn:"urn:rcollection:myplate") OR (source_id:"urn:rcollection:myplate")',
    'cuisines:("italian" OR "thai")',
    "duration:[* TO 30]",
    "status:active",
    "course_types:desserts AND NOT food_groups:fish",
])
def test_the_filters_the_ui_builds_still_work(client, fq):
    response = client.post("/api/v2/recipes/search", json={"fq": [fq], "sort": ["title.kw:asc"]})
    assert response.status_code == 200, response.text
    clause = client.searches[0]["filters"][0]["query_string"]
    # Unfielded terms no longer search every field, creator included.
    assert clause["default_field"] == "all_text"
    assert clause["allow_leading_wildcard"] is False


def test_sorting_facets_and_highlighting_on_creator_are_refused_for_members(client):
    for body in ({"sort": ["creator:asc"]}, {"facets": ["creator"]}, {"highlight": ["creator"]}):
        assert client.post("/api/v2/recipes/search", json=body).status_code == 422
    assert client.post("/api/v2/recipes/search", json={"sort": ["_score:desc"]}).status_code == 200


def test_a_console_role_may_still_filter_on_creator(client):
    response = client.post("/api/v2/recipes/search", json={"fq": ["creator:abc"]}, headers=EXPERT)
    assert response.status_code == 200
    assert "default_field" not in client.searches[0]["filters"][0]["query_string"]


def test_paging_past_the_result_window_is_a_422_not_a_503(client):
    response = client.post("/api/v2/recipes/search", json={"offset": 99_990, "limit": 20})
    assert response.status_code == 422


@pytest.mark.parametrize("query, fields", [
    ('source_id:"urn:rcollection:x"', ["source_id"]),
    (r"collection_urn:urn\:rcollection\:x", ["collection_urn"]),
    ("title:/sh.*/", ["title"]),
    ("3f*", []),
    ("_exists_:creator", ["creator"]),
])
def test_the_field_scanner(query, fields):
    assert C.lucene_fields(query) == fields


def test_meal_plan_inputs_are_bounded():
    from pydantic import ValidationError

    from recipe_wrangler.api.routers.tools import FindRecipesRequest, MealPlanRequest

    with pytest.raises(ValidationError):
        MealPlanRequest(slots=[{"slot": "dinner"}] * 21)
    with pytest.raises(ValidationError):
        MealPlanRequest(slots=[{"slot": "dinner"}], cuisines=["x"] * 101)
    # A fortnight of already-planned recipes is fine.
    MealPlanRequest(slots=[{"slot": "dinner"}], exclude_recipe_ids=[f"r{i}" for i in range(500)])
    with pytest.raises(ValidationError):
        FindRecipesRequest(q="x" * 1001)
