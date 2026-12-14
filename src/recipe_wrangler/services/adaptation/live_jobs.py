"""Live adaptation runs off the request thread, so a slow engine never holds a request past the caller's timeout.

A request waits up to ADAPT_LIVE_WAIT_S (default 8 s: fast engines answer at once, slow ones go `pending`; the UI polls) for the run. If the run is still going, `run` returns None (the route answers
`pending`) and the run carries on; the next identical request joins it instead of starting another. A run that outlived the wait keeps its
row for ADAPT_LIVE_TTL_S (default 30 min), so the caller's next request (a poll, or reopening the recipe) gets it at once. A run that
finished within the wait is not kept, exactly as before. A run that raised is not kept either: the request that collects it gets the error,
the next one starts again.

Each lane (the route uses one per mode) runs at most ADAPT_LIVE_WORKERS (default 2) runs at once; more wait in that lane's queue, so slow
nutrition runs never hold up a sustainability, cost or time answer. The registry is in memory: the API is one uvicorn process in one pod.
With several processes a poll could land on another one and start a second run (correct, only slower).
"""
from __future__ import annotations

import contextvars
import copy
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Hashable


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


class _Job:
    __slots__ = ('future', 'kept', 'finished_at')

    def __init__(self, future: Future):
        self.future = future
        self.kept = False  # True once a request gave up waiting: the row is then kept for the next request
        self.finished_at: float | None = None


_LOCK = threading.Lock()
_JOBS: dict[Hashable, _Job] = {}
_POOLS: dict[str, ThreadPoolExecutor] = {}


def _pool(lane: str) -> ThreadPoolExecutor:
    """The lane's executor, made on first use (call with _LOCK held)."""
    if lane not in _POOLS:
        _POOLS[lane] = ThreadPoolExecutor(max_workers=max(1, int(_env_float('ADAPT_LIVE_WORKERS', 2))), thread_name_prefix=f'adapt-live-{lane}')
    return _POOLS[lane]


def _finished(job: _Job) -> None:
    with _LOCK:
        job.finished_at = time.monotonic()


def _expire(now: float, ttl: float) -> None:
    for key in [k for k, j in _JOBS.items() if j.finished_at is not None and now - j.finished_at > ttl]:
        del _JOBS[key]


def _forget(key: Hashable, job: _Job) -> None:
    with _LOCK:
        if _JOBS.get(key) is job:
            del _JOBS[key]


def run(key: Hashable, fn: Callable[..., dict], *args: Any, lane: str = 'default') -> dict | None:
    """fn(*args), shared by every request with the same key; None while the run is still going after the wait."""
    with _LOCK:
        _expire(time.monotonic(), _env_float('ADAPT_LIVE_TTL_S', 1800))
        job = _JOBS.get(key)
        started = job is None
        if started:
            # The first caller's context (request id for the logs) goes with the run.
            job = _JOBS[key] = _Job(_pool(lane).submit(contextvars.copy_context().run, fn, *args))
    if started:  # outside the lock: a run that already finished calls back at once, in this thread
        job.future.add_done_callback(lambda _f, j=job: _finished(j))
    try:
        row = job.future.result(timeout=max(0.0, _env_float('ADAPT_LIVE_WAIT_S', 8)))
    except FutureTimeout:
        with _LOCK:
            job.kept = True
        return None
    except Exception:
        _forget(key, job)
        raise
    if not job.kept:
        _forget(key, job)
    return copy.deepcopy(row)  # callers fill in `reason`; a kept row must stay as the engine returned it


def reset() -> None:
    """Forget every run (tests). Runs already executing finish on their own."""
    with _LOCK:
        _JOBS.clear()
