"""GET /api/v1/recipes/{id}/adaptations reads one stored row; the database is mocked."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.repositories import recipe_adaptations as repo
from recipe_wrangler.services.adaptation import adaptation_row as ar
from recipe_wrangler.services.adaptation.router import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)

ADAPTED = dict(recipe_id="r1", mode="sustainability", region="IE", version="2026-11-18", status="adapted", is_adapted=True, reason_code=None,
               original={"title": "Beef stew"}, adapted={"title": "Chicken stew"}, swap={"candidate_label": "chicken"},
               benefit={"tip": "We replace the beef with chicken because it has 84% lower CO2e per kg."}, provenance={})
NONE = dict(ADAPTED, status="no_suggestion", is_adapted=False, reason_code="no_lower_impact_option", original=None, adapted=None, swap=None, benefit=None)


@pytest.fixture(autouse=True)
def clean_live_runs(monkeypatch):
    from recipe_wrangler.services.adaptation import live_jobs
    monkeypatch.setattr("recipe_wrangler.services.adaptation.fallback.recipe_doc", lambda _: None)
    live_jobs.reset()
    yield
    live_jobs.reset()


def fake(row):
    return lambda recipe_id, mode, region: dict(row) if row else None


def fake_any(row):
    return lambda recipe_id, mode: dict(row) if row else None


def test_adapted_row_is_returned(monkeypatch):
    monkeypatch.setattr(repo, "get_adaptation", fake(ADAPTED))
    r = client.get("/api/v1/recipes/r1/adaptations", params={"region": "IE"})
    assert r.status_code == 200 and r.json()["adapted"]["title"] == "Chicken stew" and r.json()["is_adapted"] is True and r.json()["reason"] is None


def test_no_suggestion_row_carries_the_reason_sentence(monkeypatch):
    monkeypatch.setattr(repo, "get_adaptation", fake(NONE))
    body = client.get("/api/v1/recipes/r1/adaptations", params={"region": "IE"}).json()
    assert body["is_adapted"] is False and body["reason_code"] == "no_lower_impact_option" and "lower-impact" in body["reason"]


def test_cost_and_time_are_no_longer_modes():
    for mode in ("cost", "time"):
        assert client.get("/api/v1/recipes/r1/adaptations", params={"region": "IE", "mode": mode}).status_code == 422


def test_missing_region_answers_from_the_home_region_row_marked_with_it(monkeypatch):
    monkeypatch.setattr(repo, "get_adaptation", fake(None))
    monkeypatch.setattr(repo, "get_any_adaptation", fake_any(ADAPTED))
    body = client.get("/api/v1/recipes/r1/adaptations", params={"region": "EU", "mode": "sustainability"}).json()
    assert body["region"] == "IE" and body["region_fallback"] is True and body["requested_region"] == "EU"
    assert body["is_adapted"] is True and body["adapted"]["title"] == "Chicken stew"


def test_missing_row_runs_the_engine_and_a_fast_run_answers_at_once(monkeypatch):
    monkeypatch.setattr(repo, "get_adaptation", fake(None))
    monkeypatch.setattr(repo, "get_any_adaptation", fake_any(None))
    monkeypatch.setitem(ar.MODES, "nutrition", (lambda *a: dict(ADAPTED, mode="nutrition", source="live"), False, {}))
    body = client.get("/api/v1/recipes/r1/adaptations", params={"region": "IE", "mode": "nutrition"}).json()
    assert body["source"] == "live" and body["is_adapted"] is True  # within ADAPT_LIVE_WAIT_S, so no pending round trip


def test_missing_row_with_a_slow_engine_answers_pending_with_retry_after(monkeypatch):
    import threading
    monkeypatch.setenv("ADAPT_LIVE_WAIT_S", "0.1")
    gate = threading.Event()
    monkeypatch.setattr(repo, "get_adaptation", fake(None))
    monkeypatch.setattr(repo, "get_any_adaptation", fake_any(None))
    monkeypatch.setitem(ar.MODES, "nutrition", (lambda *a: gate.wait(5) and dict(ADAPTED, mode="nutrition", source="live"), False, {}))
    try:
        first = client.get("/api/v1/recipes/r1/adaptations", params={"region": "IE", "mode": "nutrition"}).json()
        assert first["status"] == "pending" and first["retry_after_seconds"] > 0
    finally:
        gate.set()
    body = client.get("/api/v1/recipes/r1/adaptations", params={"region": "IE", "mode": "nutrition"}).json()
    assert body["source"] == "live" and body["is_adapted"] is True


def test_missing_row_without_a_scheduler_runs_the_engine_inline(monkeypatch):
    monkeypatch.setattr(repo, "get_adaptation", fake(None))
    monkeypatch.setattr(repo, "get_any_adaptation", fake_any(None))
    monkeypatch.setitem(ar.MODES, "nutrition", (lambda *a: dict(ADAPTED, mode="nutrition", source="live"), False, {}))
    row = ar.adaptation_row("r1", "nutrition", "IE")
    assert row["source"] == "live" and row["is_adapted"] is True


def test_bad_region_or_missing_region_is_422():
    assert client.get("/api/v1/recipes/r1/adaptations", params={"region": "XX"}).status_code == 422
    assert client.get("/api/v1/recipes/r1/adaptations").status_code == 422
