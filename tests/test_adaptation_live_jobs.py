"""live_jobs: the bounded registry the adaptations route runs its engines through."""
import threading

import pytest

from recipe_wrangler.services.adaptation import live_jobs


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setenv("ADAPT_LIVE_WAIT_S", "0.2")
    live_jobs.reset()
    yield
    live_jobs.reset()


def counting(row, gate=None):
    calls = []

    def engine(*a):
        calls.append(a)
        if gate is not None:
            assert gate.wait(5), "test gate never opened"
        return dict(row)
    return engine, calls


def test_a_fast_run_is_not_kept():
    engine, calls = counting({"status": "adapted"})
    assert live_jobs.run("k", engine) == {"status": "adapted"}
    assert live_jobs.run("k", engine) == {"status": "adapted"}
    assert len(calls) == 2


def test_a_slow_run_is_shared_and_kept_for_the_next_request():
    gate = threading.Event()
    engine, calls = counting({"status": "adapted"}, gate)
    assert live_jobs.run("k", engine) is None
    assert live_jobs.run("k", engine) is None  # joins the run in flight
    gate.set()
    assert live_jobs.run("k", engine) == {"status": "adapted"}
    assert live_jobs.run("k", engine) == {"status": "adapted"}  # kept within the TTL
    assert len(calls) == 1


def test_an_engine_error_reaches_one_request_and_the_next_starts_again():
    calls = []

    def broken(*a):
        calls.append(a)
        raise RuntimeError("graph down")
    with pytest.raises(RuntimeError):
        live_jobs.run("k", broken)
    with pytest.raises(RuntimeError):
        live_jobs.run("k", broken)
    assert len(calls) == 2


def test_a_kept_row_expires(monkeypatch):
    gate = threading.Event()
    engine, calls = counting({"status": "adapted"}, gate)
    assert live_jobs.run("k", engine) is None
    gate.set()
    monkeypatch.setenv("ADAPT_LIVE_TTL_S", "60")
    assert live_jobs.run("k", engine) == {"status": "adapted"}
    live_jobs._JOBS["k"].finished_at -= 61  # finished longer ago than the TTL
    assert live_jobs.run("k", engine) == {"status": "adapted"}
    assert len(calls) == 2


def test_the_kept_row_is_not_changed_by_the_caller():
    gate = threading.Event()
    engine, _ = counting({"status": "no_suggestion", "reason": None}, gate)
    assert live_jobs.run("k", engine) is None
    gate.set()
    live_jobs.run("k", engine)["reason"] = "filled in"
    assert live_jobs.run("k", engine)["reason"] is None


def test_a_busy_lane_does_not_hold_up_another(monkeypatch):
    monkeypatch.setenv("ADAPT_LIVE_WORKERS", "1")
    gate = threading.Event()
    slow, _ = counting({"status": "adapted"}, gate)
    try:
        assert live_jobs.run("slow", slow, lane="busy-a") is None
        assert live_jobs.run("fast", lambda: {"status": "adapted"}, lane="free-b") == {"status": "adapted"}
    finally:
        gate.set()
