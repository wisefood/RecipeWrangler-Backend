"""adaptation_row region fallback and background pending; the database is mocked."""
from recipe_wrangler.repositories import recipe_adaptations as repo
from recipe_wrangler.services.adaptation import adaptation_row as ar

HOME = dict(recipe_id="r1", mode="nutrition", region="IE", version="2026-11-20", status="adapted", is_adapted=True, reason_code=None,
            original={"lines": ["200g cod"]}, adapted={"lines": ["200g hake"]}, swap=[{"candidate_label": "hake"}], benefit={"tip": "x"}, provenance={})


def patch_repo(monkeypatch, exact, any_row):
    monkeypatch.setattr(repo, "get_adaptation", lambda *a: dict(exact) if exact else None)
    monkeypatch.setattr(repo, "get_any_adaptation", lambda *a: dict(any_row) if any_row else None)
    monkeypatch.setitem(ar.MODES, "nutrition", (lambda *a: {"status": "adapted", "source": "live", "region": a[1], "is_adapted": True}, False, {}))
    monkeypatch.setattr(ar, "_background_runs", {})


def test_exact_region_row_is_answered_as_is(monkeypatch):
    patch_repo(monkeypatch, HOME, HOME)
    row = ar.adaptation_row("r1", "nutrition", "IE")
    assert row["region"] == "IE" and "region_fallback" not in row and "requested_region" not in row


def test_missing_region_falls_back_to_the_home_region_row_marked_with_it(monkeypatch):
    patch_repo(monkeypatch, None, HOME)
    row = ar.adaptation_row("r1", "nutrition", "EU")
    assert row["region"] == "IE" and row["region_fallback"] is True and row["requested_region"] == "EU"
    assert row["status"] == "adapted" and row["is_adapted"] is True  # answered from the stored row, no live engine ran


def test_no_stored_row_at_all_returns_pending_once_and_runs_in_background(monkeypatch):
    patch_repo(monkeypatch, None, None)
    scheduled = []
    background = lambda fn, *a: scheduled.append((fn, a))
    row = ar.adaptation_row("r1", "nutrition", "EU", background=background)
    assert row["status"] == "pending" and row["is_adapted"] is False and row["region"] == "EU" and row["reason"]
    assert len(scheduled) == 1
    again = ar.adaptation_row("r1", "nutrition", "EU", background=background)
    assert again["status"] == "pending" and len(scheduled) == 1  # the run is claimed, not scheduled twice
    scheduled[0][0](*scheduled[0][1])  # the background task runs the engine
    polled = ar.adaptation_row("r1", "nutrition", "EU", background=background)
    assert polled["status"] == "adapted" and polled["source"] == "live" and len(scheduled) == 1


def test_restrictions_get_their_own_background_run(monkeypatch):
    patch_repo(monkeypatch, None, None)
    scheduled = []
    background = lambda fn, *a: scheduled.append((fn, a))
    assert ar.adaptation_row("r1", "nutrition", "EU", background=background)["status"] == "pending"
    assert ar.adaptation_row("r1", "nutrition", "EU", allergens=["fish"], background=background)["status"] == "pending"
    assert len(scheduled) == 2  # an unrestricted run must not answer a restricted request


def test_no_stored_row_without_a_scheduler_runs_the_engine_inline(monkeypatch):
    patch_repo(monkeypatch, None, None)
    row = ar.adaptation_row("r1", "nutrition", "EU")
    assert row["source"] == "live" and row["status"] == "adapted"
