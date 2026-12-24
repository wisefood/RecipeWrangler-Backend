"""Live adaptation runs off the request thread, so a slow engine never holds a request past the caller's timeout.

A request waits up to ADAPT_LIVE_WAIT_S (default 8 s: fast engines answer at once, slow ones go `pending`; the UI polls) for the run. If the run is still going, `run` returns None (the route answers
`pending`) and the run carries on; the next identical request joins it instead of starting another. A run that outlived the wait keeps its
row for ADAPT_LIVE_TTL_S (default 30 min), so the caller's next request (a poll, or reopening the recipe) gets it at once. A run that
finished within the wait is not kept, exactly as before. A run that raised is not kept either: the request that collects it gets the error,
the next one starts again.

Each lane (the route uses one per mode) runs at most ADAPT_LIVE_WORKERS (default 2) runs at once; more wait in that lane's queue, so slow
nutrition runs never hold up a sustainability, cost or time answer. The registry is in memory: the API is one uvicorn process in one pod.
With several processes a poll could land on another one and start a second run (correct, only slower).

Bounds (RW-4), so reads cannot grow work without limit: a lane holds at most ADAPT_LIVE_MAX_QUEUED (default 32) unfinished runs and the
registry at most ADAPT_LIVE_MAX_JOBS (default 256) entries; past either, a new run is not started and the request answers `pending` (the
client's next poll tries again). An unfinished run older than ADAPT_LIVE_TTL_S is forgotten too (cancelled if it never started). At most
ADAPT_LIVE_MAX_WAITERS (default 16) requests wait at once; more answer `pending` straight away, so polls cannot hold every threadpool worker.
"""
from __future__ import annotations

import contextvars
import copy
import logging
import os
import threading
import time
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Hashable

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


class _Job:
    __slots__ = ('future', 'kept', 'finished_at', 'created_at', 'lane')

    def __init__(self, future: Future, lane: str = 'default'):
        self.future = future
        self.kept = False  # True once a request gave up waiting: the row is then kept for the next request
        self.finished_at: float | None = None
        self.created_at = time.monotonic()
        self.lane = lane


_LOCK = threading.Lock()
_JOBS: dict[Hashable, _Job] = {}
_POOLS: dict[str, ThreadPoolExecutor] = {}
_WAITERS = 0  # requests currently blocked on a run (guarded by _LOCK)


def _pool(lane: str) -> ThreadPoolExecutor:
    """The lane's executor, made on first use (call with _LOCK held)."""
    if lane not in _POOLS:
        _POOLS[lane] = ThreadPoolExecutor(max_workers=max(1, int(_env_float('ADAPT_LIVE_WORKERS', 2))), thread_name_prefix=f'adapt-live-{lane}')
    return _POOLS[lane]


def _finished(job: _Job) -> None:
    with _LOCK:
        job.finished_at = time.monotonic()


def _expire(now: float, ttl: float) -> None:
    """Forget finished runs older than the TTL, and unfinished ones that have waited or run that long."""
    for key, job in list(_JOBS.items()):
        if job.finished_at is not None:
            if now - job.finished_at > ttl:
                del _JOBS[key]
        elif now - job.created_at > ttl:
            job.future.cancel()  # only a run that never started is actually stopped
            del _JOBS[key]


def _full(lane: str) -> bool:
    """Whether a new run may not be started (call with _LOCK held)."""
    if len(_JOBS) >= max(1, int(_env_float('ADAPT_LIVE_MAX_JOBS', 256))):
        return True
    unfinished = sum(1 for j in _JOBS.values() if j.lane == lane and j.finished_at is None)
    return unfinished >= max(1, int(_env_float('ADAPT_LIVE_MAX_QUEUED', 32)))


def _forget(key: Hashable, job: _Job) -> None:
    with _LOCK:
        if _JOBS.get(key) is job:
            del _JOBS[key]


def run(key: Hashable, fn: Callable[..., dict], *args: Any, lane: str = 'default') -> dict | None:
    """fn(*args), shared by every request with the same key; None while the run is still going after the wait, or when the
    lane is full and no run was started (the caller answers `pending` either way and the client polls again)."""
    global _WAITERS
    with _LOCK:
        _expire(time.monotonic(), _env_float('ADAPT_LIVE_TTL_S', 1800))
        job = _JOBS.get(key)
        started = job is None
        if started:
            if _full(lane):
                logger.info('live adaptation lane %s is full; not starting another run', lane)
                return None
            # The first caller's context (request id for the logs) goes with the run.
            job = _JOBS[key] = _Job(_pool(lane).submit(contextvars.copy_context().run, fn, *args), lane)
        waiting = _WAITERS < max(0, int(_env_float('ADAPT_LIVE_MAX_WAITERS', 16)))
        if waiting:
            _WAITERS += 1
    if started:  # outside the lock: a run that already finished calls back at once, in this thread
        job.future.add_done_callback(lambda _f, j=job: _finished(j))
    try:
        wait = max(0.0, _env_float('ADAPT_LIVE_WAIT_S', 8)) if waiting else 0.0
        row = job.future.result(timeout=wait)
    except FutureTimeout:
        with _LOCK:
            job.kept = True
        return None
    except CancelledError:
        _forget(key, job)
        return None
    except Exception:
        _forget(key, job)
        raise
    finally:
        if waiting:
            with _LOCK:
                _WAITERS -= 1
    if not job.kept:
        _forget(key, job)
    return copy.deepcopy(row)  # callers fill in `reason`; a kept row must stay as the engine returned it


def reset() -> None:
    """Forget every run (tests). Runs already executing finish on their own."""
    with _LOCK:
        _JOBS.clear()
