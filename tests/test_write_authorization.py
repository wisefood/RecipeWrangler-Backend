"""Writes and console reads need an editor (RW-1, RW-2).

Every route that changes the corpus took no caller at all: one request from
any pod on the cluster could withdraw every recipe, rewrite instructions or
clear declared allergens. They now require admin or expert, read from the
verified identity; withdrawing the whole corpus takes an admin and an explicit
confirmation. Reads FoodChat's anonymous client makes keep working.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.api import assertion
from recipe_wrangler.api.routers import generic, recipes as R
from recipe_wrangler.schemas import RecipeStatusResponse, RecipeUpdateResponse, RecipeCreateResponse

ANON: dict[str, str] = {}
MEMBER = {"X-User-Sub": "m-1", "X-User-Roles": "member"}
AGENT = {"X-User-Sub": "a-1", "X-User-Roles": "agent"}
EXPERT = {"X-User-Sub": "e-1", "X-User-Roles": "expert"}
ADMIN = {"X-User-Sub": "ad-1", "X-User-Roles": "admin"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv(assertion.SECRET_ENV, raising=False)
    calls: list[tuple] = []

    def status(recipe_ids, status, reason):
        calls.append(("status", tuple(recipe_ids), status))
        return RecipeStatusResponse(status=status, requested=len(recipe_ids), updated=len(recipe_ids))

    monkeypatch.setattr(R, "_apply_recipe_status", status)
    monkeypatch.setattr(R, "_recipe_update_sync",
                        lambda rid, payload: calls.append(("patch", rid)) or RecipeUpdateResponse(recipe_id=rid, updated_fields=["title"]))
    monkeypatch.setattr(R, "_recipe_create_sync",
                        lambda payload, caller: calls.append(("create", caller.sub)) or RecipeCreateResponse(recipe_id="new"))
    monkeypatch.setattr(R, "resolve_recipe_ids_by_query", lambda where, params: ["r1", "r2"])
    monkeypatch.setattr(R.status_job_guard, "try_claim", lambda status, n: None)
    monkeypatch.setattr(R, "_run_status_job", lambda *a: calls.append(("job",) + tuple(a[1:2])))
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(R.router)
    with TestClient(app) as test_client:
        test_client.calls = calls
        yield test_client


WRITES = [
    ("post", "/recipes/disable", {"recipe_ids": ["r1"]}),
    ("post", "/recipes/enable", {"recipe_ids": ["r1"]}),
    ("post", "/recipes/r1/disable", {"reason": "x"}),
    ("post", "/recipes/r1/enable", None),
    ("post", "/recipes/disable-by-query", {"diet_tags": ["vegan"]}),
    ("patch", "/recipes/r1", {"title": "New title"}),
    ("post", "/recipes/", {"title": "T", "ingredients": ["1 egg"], "duration": 5, "serves": 1}),
    ("post", "/recipes/url/preview", {"url": "https://example.org/r"}),
    ("post", "/recipes/url/import", {"url": "https://example.org/r"}),
]


@pytest.mark.parametrize("method,path,body", WRITES)
def test_anonymous_writes_are_refused_with_401(client, method, path, body):
    response = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
    assert response.status_code == 401, response.text
    assert client.calls == []


@pytest.mark.parametrize("headers", [MEMBER, AGENT])
@pytest.mark.parametrize("method,path,body", WRITES)
def test_members_and_agents_cannot_write(client, method, path, body, headers):
    kwargs = {"headers": headers}
    if body is not None:
        kwargs["json"] = body
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 403, response.text
    assert client.calls == []


@pytest.mark.parametrize("method,path,body", [w for w in WRITES if "/url/" not in w[1]])
@pytest.mark.parametrize("headers", [EXPERT, ADMIN])
def test_editors_can_write(client, method, path, body, headers):
    kwargs = {"headers": headers}
    if body is not None:
        kwargs["json"] = body
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code in (200, 202), response.text
    assert client.calls


def test_a_spoofed_role_header_is_ignored_once_the_secret_is_set(client, monkeypatch):
    """The audit's live check: X-User-Roles: admin turned 403 into 200."""
    monkeypatch.setenv(assertion.SECRET_ENV, "s3cret")
    assert client.post("/recipes/disable", json={"recipe_ids": ["r1"]}, headers=ADMIN).status_code == 401
    signed = {assertion.HEADER: assertion.sign("ad-1", ["admin"], "s3cret")}
    assert client.post("/recipes/disable", json={"recipe_ids": ["r1"]}, headers=signed).status_code == 200
    forged = {assertion.HEADER: assertion.sign("ad-1", ["admin"], "guessed")}
    response = client.post("/recipes/disable", json={"recipe_ids": ["r1"]}, headers=forged)
    assert response.status_code == 401
    assert response.json()["error"]["title"] == "InvalidIdentityAssertion"


class TestWithdrawingEverything:
    def test_needs_allow_unfiltered(self, client):
        response = client.post("/recipes/disable-by-query", json={}, headers=ADMIN)
        assert response.status_code == 400

    def test_an_expert_cannot(self, client):
        response = client.post("/recipes/disable-by-query", json={"allow_unfiltered": True}, headers=EXPERT)
        assert response.status_code == 403
        assert client.calls == []

    def test_an_admin_must_confirm(self, client):
        response = client.post("/recipes/disable-by-query", json={"allow_unfiltered": True}, headers=ADMIN)
        assert response.status_code == 400
        assert "confirm" in response.json()["error"]["detail"]
        assert client.calls == []

    def test_an_admin_who_confirms_can(self, client):
        response = client.post(
            "/recipes/disable-by-query",
            json={"allow_unfiltered": True, "confirm": R.UNFILTERED_DISABLE_CONFIRMATION},
            headers=ADMIN,
        )
        assert response.status_code == 202, response.text
        assert response.json()["requested"] == 2


class TestConsoleReads:
    def test_withdrawn_recipes_need_a_console_role(self, client, monkeypatch):
        monkeypatch.setattr(R, "_catalog_recipe_by_id", lambda rid, include_disabled=False: None)
        assert client.get("/recipes/r1?include_disabled=true").status_code == 401
        assert client.get("/recipes/r1?include_disabled=true", headers=MEMBER).status_code == 403
        # An agent (a console reader) passes the check and gets a plain 404.
        assert client.get("/recipes/r1?include_disabled=true", headers=AGENT).status_code == 404

    def test_param_search_include_disabled_needs_a_console_role(self, client, monkeypatch):
        monkeypatch.setattr(R, "search_recipes_es", lambda c: {"results": [], "total": 0})
        monkeypatch.setattr(R, "report_search", lambda **kw: None)
        assert client.post("/recipes/param_search", json={"include_disabled": True}).status_code == 401
        assert client.post("/recipes/param_search", json={"include_disabled": True}, headers=EXPERT).status_code == 200
        # The everyday search, without the flag, stays open to anyone.
        assert client.post("/recipes/param_search", json={}).status_code == 200

    def test_search_include_disabled_needs_a_console_role(self, client):
        response = client.post("/recipes/search", json={"question": "", "include_disabled": True})
        assert response.status_code == 401


def test_ingest_routes_need_an_editor(monkeypatch):
    from recipe_wrangler.api.routers import ingest

    monkeypatch.delenv(assertion.SECRET_ENV, raising=False)
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(ingest.router)
    monkeypatch.setattr(ingest.runs, "recent", lambda limit=20: [])
    with TestClient(app) as test_client:
        assert test_client.get("/api/v1/ingest/source/runs").status_code == 401
        assert test_client.get("/api/v1/ingest/source/runs", headers=AGENT).status_code == 403
        assert test_client.get("/api/v1/ingest/source/runs", headers=EXPERT).status_code == 200


def test_an_ingest_start_claims_its_slot_atomically_and_keeps_its_task(monkeypatch):
    """check-then-create let two concurrent starts exceed the limit, and a task
    nobody holds can be collected mid-run (RW-14)."""
    from recipe_wrangler.api.routers import ingest
    from recipe_wrangler.ingest import pipeline

    monkeypatch.delenv(assertion.SECRET_ENV, raising=False)
    claimed = []
    monkeypatch.setattr(pipeline.runs, "create_if_capacity",
                        lambda state, n: claimed.append(state.id) or len(claimed) == 1)
    monkeypatch.setattr(pipeline.runs, "get", lambda run_id: {"id": run_id})

    async def fake_run(**kwargs):
        return {}

    monkeypatch.setattr(pipeline, "run_import", fake_run)
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(ingest.router)
    with TestClient(app) as test_client:
        body = {"location": "https://example.org/sitemap.xml"}
        first = test_client.post("/api/v1/ingest/source", json=body, headers=EXPERT)
        second = test_client.post("/api/v1/ingest/source", json=body, headers=EXPERT)
    assert first.status_code == 200, first.text
    assert second.status_code == 422
    assert second.json()["error"]["title"] == "ImportRefused"


def test_a_redos_pattern_is_refused_before_anything_starts(monkeypatch):
    from recipe_wrangler.api.routers import ingest

    monkeypatch.delenv(assertion.SECRET_ENV, raising=False)
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(ingest.router)
    with TestClient(app) as test_client:
        response = test_client.post(
            "/api/v1/ingest/source",
            json={"location": "https://example.org/sitemap.xml", "include": "(a+)+$"},
            headers=EXPERT,
        )
    assert response.status_code == 422


def test_foodchats_anonymous_reads_still_work(client, monkeypatch):
    """FoodChat's candidate client sends no identity at all."""
    monkeypatch.setattr(R, "_catalog_recipe_by_id", lambda rid, include_disabled=False: None)
    monkeypatch.setattr(R, "cache_get", lambda *a, **k: None)
    # A plain recipe read is a 404 for an unknown id, not a 401.
    assert client.get("/recipes/unknown").status_code == 404
    monkeypatch.setattr(R, "get_recipe_nutrition_batch", lambda ids: {}, raising=False)
    response = client.post("/recipes/details", json={"recipe_ids": ["x"]})
    assert response.status_code not in (401, 403)
