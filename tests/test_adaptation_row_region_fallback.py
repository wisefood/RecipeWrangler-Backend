"""adaptation_row region fallback and background pending; the database is mocked."""
import threading

import pytest

from recipe_wrangler.repositories import recipe_adaptations as repo
from recipe_wrangler.services.adaptation import adaptation_row as ar
from recipe_wrangler.services.adaptation import live_jobs


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setenv("ADAPT_LIVE_WAIT_S", "0.2")
    live_jobs.reset()
    yield
    live_jobs.reset()

HOME = dict(recipe_id="r1", mode="nutrition", region="IE", version="2026-11-20", status="adapted", is_adapted=True, reason_code=None,
            original={"lines": ["200g cod"]}, adapted={"lines": ["200g hake"]}, swap=[{"candidate_label": "hake"}], benefit={"tip": "x"}, provenance={})


def patch_repo(monkeypatch, exact, any_row):
    monkeypatch.setattr(repo, "get_adaptation", lambda *a: dict(exact) if exact else None)
    monkeypatch.setattr(repo, "get_any_adaptation", lambda *a: dict(any_row) if any_row else None)
    monkeypatch.setitem(ar.MODES, "nutrition", (lambda *a: {"status": "adapted", "source": "live", "region": a[1], "is_adapted": True}, False, {}))


def test_exact_region_row_is_answered_as_is(monkeypatch):
    patch_repo(monkeypatch, HOME, HOME)
    row = ar.adaptation_row("r1", "nutrition", "IE")
    assert row["region"] == "IE" and "region_fallback" not in row and "requested_region" not in row


def test_missing_region_falls_back_to_the_home_region_row_marked_with_it(monkeypatch):
    patch_repo(monkeypatch, None, HOME)
    row = ar.adaptation_row("r1", "nutrition", "EU")
    assert row["region"] == "IE" and row["region_fallback"] is True and row["requested_region"] == "EU"
    assert row["status"] == "adapted" and row["is_adapted"] is True  # answered from the stored row, no live engine ran


def test_a_slow_engine_answers_pending_then_the_finished_row(monkeypatch):
    patch_repo(monkeypatch, None, None)
    gate = threading.Event()
    calls = []

    def slow(*a):
        calls.append(a)
        assert gate.wait(5)
        return {"status": "adapted", "source": "live", "region": a[1], "is_adapted": True}
    monkeypatch.setitem(ar.MODES, "nutrition", (slow, False, {}))
    row = ar.adaptation_row("r1", "nutrition", "EU", background=True)
    assert row["status"] == "pending" and row["is_adapted"] is False and row["region"] == "EU" and row["reason"]
    assert ar.adaptation_row("r1", "nutrition", "EU", background=True)["status"] == "pending"
    gate.set()
    polled = ar.adaptation_row("r1", "nutrition", "EU", background=True)
    assert polled["status"] == "adapted" and polled["source"] == "live" and len(calls) == 1


def test_restrictions_get_their_own_run_and_allergen_order_does_not_matter(monkeypatch):
    patch_repo(monkeypatch, None, None)
    gate = threading.Event()
    calls = []

    def slow(*a):
        calls.append(a)
        assert gate.wait(5)
        return {"status": "adapted", "is_adapted": True}
    monkeypatch.setitem(ar.MODES, "nutrition", (slow, False, {}))
    try:
        assert ar.adaptation_row("r1", "nutrition", "EU", background=True)["status"] == "pending"
        assert ar.adaptation_row("r1", "nutrition", "EU", allergens=["fish", "milk"], background=True)["status"] == "pending"
        assert ar.adaptation_row("r1", "nutrition", "EU", allergens=["milk", "fish"], background=True)["status"] == "pending"
        assert len(calls) == 2  # an unrestricted run never answers a restricted request; the same allergens share one run
    finally:
        gate.set()


def test_an_engine_error_is_a_fixed_sentence_and_is_not_kept(monkeypatch):
    patch_repo(monkeypatch, None, None)
    calls = []

    def broken(*a):
        calls.append(a)
        raise RuntimeError("connection to postgresql://user:secret@db failed")
    monkeypatch.setitem(ar.MODES, "nutrition", (broken, False, {}))
    row = ar.adaptation_row("r1", "nutrition", "EU", background=True)
    assert row["status"] == "not_scored" and row["reason"] == ar.ENGINE_ERROR_REASON and "secret" not in str(row)
    ar.adaptation_row("r1", "nutrition", "EU", background=True)
    assert len(calls) == 2  # the next request retries


def test_no_stored_row_without_a_scheduler_runs_the_engine_inline(monkeypatch):
    patch_repo(monkeypatch, None, None)
    row = ar.adaptation_row("r1", "nutrition", "EU")
    assert row["source"] == "live" and row["status"] == "adapted"
