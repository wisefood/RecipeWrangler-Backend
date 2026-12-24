"""Reads cannot grow work without limit; inputs are bounded (RW-4, RW-5, RW-6, RW-14).

- The live-run key held free-form allergen strings, so ``allergens=x1,x2...``
  queued an unbounded backlog of identical runs; queued runs never expired.
- ``weight_g=1e308`` reached round() as infinity and answered 500 (seen live).
- ``/simulate/foods`` waited on a minutes-long usage count after every start.
"""

from __future__ import annotations

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from recipe_wrangler.services.adaptation import live_jobs
from recipe_wrangler.services.adaptation import simulate as S
from recipe_wrangler.services.adaptation.schemas import (
    AnalysedRecipeRequest,
    SimulationEdit,
    SimulationRequest,
    adaptation_allergens,
)


class TestAllergens:
    def test_known_names_and_aliases_fold_to_identifiers(self):
        assert adaptation_allergens(["Dairy", "milk", "nuts", " eggs "]) == ["milk", "tree_nut", "egg"]

    def test_unknown_names_are_dropped_they_match_nothing_the_engines_detect(self, monkeypatch):
        monkeypatch.delenv("RW_REJECT_UNKNOWN_ALLERGENS", raising=False)
        assert adaptation_allergens(["zz-audit-not-an-allergen", "milk"]) == ["milk"]

    def test_unknown_names_can_be_refused(self, monkeypatch):
        monkeypatch.setenv("RW_REJECT_UNKNOWN_ALLERGENS", "1")
        with pytest.raises(ValueError):
            adaptation_allergens(["kiwi"])

    def test_too_many_or_too_long_is_refused(self):
        with pytest.raises(ValueError):
            adaptation_allergens(["milk"] * 31)
        with pytest.raises(ValueError):
            adaptation_allergens(["m" * 65])

    def test_the_live_run_key_only_ever_holds_identifiers(self, monkeypatch):
        """The route folds the list before it reaches adaptation_row's key."""
        from recipe_wrangler.services.adaptation import adaptation_row, router

        seen = []
        monkeypatch.setattr(adaptation_row, "adaptation_row",
                            lambda rid, mode, region, allergens, diet, **kw: seen.append(allergens) or {
                                "recipe_id": rid, "mode": mode, "region": region, "version": "v", "status": "pending",
                                "is_adapted": False})
        app = FastAPI()
        app.include_router(router.router)
        with TestClient(app) as client:
            ok = client.get("/api/v1/recipes/r1/adaptations?mode=nutrition&region=IE"
                            "&allergens=zz-1&allergens=zz-2&allergens=Dairy")
            assert ok.status_code == 200, ok.text
            too_many = client.get("/api/v1/recipes/r1/adaptations?mode=nutrition&region=IE&"
                                  + "&".join(f"allergens=a{i}" for i in range(40)))
            assert too_many.status_code == 422
        assert seen == [["milk"]]

    def test_simulation_request_folds_allergens_too(self):
        assert SimulationRequest(region="IE", allergens=["peanuts", "zz"]).allergens == ["peanut"]


class TestLiveJobBounds:
    @pytest.fixture(autouse=True)
    def clean(self, monkeypatch):
        monkeypatch.setenv("ADAPT_LIVE_WAIT_S", "0.05")
        live_jobs.reset()
        yield
        live_jobs.reset()

    def test_a_full_lane_starts_no_new_run(self, monkeypatch):
        monkeypatch.setenv("ADAPT_LIVE_MAX_QUEUED", "2")
        gate = threading.Event()
        calls = []

        def slow(*a):
            calls.append(a)
            gate.wait(5)
            return {"status": "adapted"}

        assert live_jobs.run("a", slow, lane="nutrition") is None
        assert live_jobs.run("b", slow, lane="nutrition") is None
        assert live_jobs.run("c", slow, lane="nutrition") is None  # refused, not queued
        assert "c" not in live_jobs._JOBS
        # Another lane is not held up by this one.
        assert live_jobs.run("d", lambda: {"status": "ok"}, lane="cost") == {"status": "ok"}
        gate.set()

    def test_the_registry_has_a_size_cap(self, monkeypatch):
        monkeypatch.setenv("ADAPT_LIVE_MAX_JOBS", "1")
        gate = threading.Event()
        assert live_jobs.run("a", lambda: gate.wait(5) and {"x": 1}) is None
        assert live_jobs.run("b", lambda: {"x": 2}) is None
        assert list(live_jobs._JOBS) == ["a"]
        gate.set()

    def test_an_unfinished_run_older_than_the_ttl_is_forgotten(self, monkeypatch):
        gate = threading.Event()
        assert live_jobs.run("a", lambda: gate.wait(5) and {"x": 1}) is None
        job = live_jobs._JOBS["a"]
        job.created_at -= 10_000
        with live_jobs._LOCK:
            live_jobs._expire(job.created_at + 10_000, 1800)
        assert "a" not in live_jobs._JOBS
        gate.set()

    def test_past_the_waiter_cap_a_request_does_not_wait(self, monkeypatch):
        monkeypatch.setenv("ADAPT_LIVE_WAIT_S", "5")
        monkeypatch.setenv("ADAPT_LIVE_MAX_WAITERS", "0")
        gate = threading.Event()
        import time

        started = time.monotonic()
        assert live_jobs.run("a", lambda: gate.wait(5) and {"x": 1}) is None
        assert time.monotonic() - started < 1.0
        gate.set()


class TestSimulateInputs:
    def test_absurd_grams_are_a_422_not_a_500(self):
        with pytest.raises(ValidationError):
            SimulationEdit(position=0, op="grams", weight_g=1e308)
        with pytest.raises(ValidationError):
            SimulationEdit(position=0, op="grams", weight_g=float("inf"))
        assert SimulationEdit(position=0, op="grams", weight_g=10_000).weight_g == 10_000

    def test_too_many_edits(self):
        with pytest.raises(ValidationError):
            SimulationRequest(region="IE", edits=[{"position": i, "op": "remove"} for i in range(101)])

    def test_rounding_never_raises_on_a_non_finite_value(self):
        assert S._rounded({"energy_kcal": float("inf"), "sodium_mg": float("nan"), "sugar_g": 1.234, "x": None}) == {
            "energy_kcal": None, "sodium_mg": None, "sugar_g": 1.2, "x": None}

    def test_the_foods_search_text_is_bounded(self, monkeypatch):
        from recipe_wrangler.services.adaptation import router

        app = FastAPI()
        app.include_router(router.router)
        with TestClient(app) as client:
            response = client.get("/api/v1/recipes/r1/simulate/foods?region=IE&position=0&q=" + "a" * 101)
        assert response.status_code == 422


class TestUsageNeverWaits:
    @pytest.fixture(autouse=True)
    def clean(self):
        S._USAGE.clear()
        S._USAGE_LOADERS.clear()
        S._USAGE_FAILED_AT.clear()
        yield
        S._USAGE.clear()
        S._USAGE_LOADERS.clear()
        S._USAGE_FAILED_AT.clear()

    def test_a_cold_count_answers_503_with_retry_after_and_loads_in_the_background(self, monkeypatch):
        from recipe_wrangler.services.adaptation import router

        gate = threading.Event()
        counted = []

        def count(release_id):
            counted.append(release_id)
            gate.wait(5)
            return {"chicken": 3}

        line = dict(position=0, text="chicken", name="chicken", label="Chicken, raw", weight_g=100.0, role="poultry")
        monkeypatch.setattr(S, "_count_usage", count)
        monkeypatch.setattr(S, "_recent_load", lambda *a: dict(release_id="rel", source="irish", lines={0: line}))
        monkeypatch.setattr(S, "targets", lambda *a: {})
        monkeypatch.setattr(S, "_recent_swaps", lambda *a: [])
        app = FastAPI()
        app.include_router(router.router)
        with TestClient(app) as client:
            first = client.get("/api/v1/recipes/r1/simulate/foods?region=IE&position=0")
            second = client.get("/api/v1/recipes/r1/simulate/foods?region=IE&position=0")
            assert first.status_code == 503
            assert first.headers["Retry-After"] == "30"
            assert first.json()["detail"]["code"] == "simulate_loading"
            assert second.status_code == 503
            gate.set()
            S._USAGE_LOADERS["rel"].join(5)
            assert counted == ["rel"]  # one count, however many requests asked
            assert client.get("/api/v1/recipes/r1/simulate/foods?region=IE&position=0").status_code == 200

    def test_a_failed_count_is_not_retried_on_every_request(self, monkeypatch):
        def broken(release_id):
            raise RuntimeError("statement timeout")

        monkeypatch.setattr(S, "_count_usage", broken)
        with pytest.raises(S.NotReady):
            S.usage("rel")
        S._USAGE_LOADERS["rel"].join(5)
        assert "rel" in S._USAGE_FAILED_AT
        with pytest.raises(S.NotReady):
            S.usage("rel")
        assert not S._USAGE_LOADERS["rel"].is_alive()  # no new loader inside the back-off

    def test_the_count_has_its_own_statement_timeout(self, monkeypatch):
        monkeypatch.setenv("RW_USAGE_COUNT_TIMEOUT_S", "120")
        assert S._usage_timeout_ms() == 120_000


class TestAnalysisSize:
    def test_an_oversized_analysis_is_refused(self, monkeypatch):
        monkeypatch.setenv("RW_ADAPT_ANALYSIS_MAX_BYTES", "1000")
        with pytest.raises(ValidationError):
            AnalysedRecipeRequest(region="IE", analysis={"title": "x" * 2000})

    def test_too_many_directions_are_refused(self):
        with pytest.raises(ValidationError):
            AnalysedRecipeRequest(region="IE", analysis={"directions": ["stir"] * 201})


class TestInlineCachesAreBounded:
    def test_lru(self):
        from recipe_wrangler.services.adaptation.inline_recipe import _Bounded

        cache = _Bounded(2)
        cache["a"] = 1
        cache["b"] = 2
        assert cache.get("a") == 1  # read: now the newest
        cache["c"] = 3
        assert list(cache) == ["a", "c"]
        assert cache.get("b") is None
