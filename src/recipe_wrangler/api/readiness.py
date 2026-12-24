"""Startup warmups as state a readiness probe can read (RW-6).

``/health`` always answered ``ok``, and the warmups ran in daemon threads that
only logged failures, so a rollout sent traffic to a pod before anything was
loaded: /simulate/foods hung for minutes and the first /profile paid for the
embedding model. Each warmup now records whether it is pending, done or
failed, is retried with backoff when it fails, and ``/ready`` answers 200 only
once every gating warmup has finished (succeeded, or failed for the first
time: a pod with a broken dependency still serves what it can, and the body
says what is missing).

``/health`` stays a cheap liveness check.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger(__name__)

#: Seconds before each retry of a failed warmup.
RETRY_DELAYS = (30.0, 120.0, 300.0)


@dataclass
class Warmup:
    name: str
    gating: bool = True
    state: str = "pending"  # pending | running | ok | failed
    attempts: int = 0
    seconds: float | None = None
    error: str | None = None  # the exception type only
    finished_once: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def as_dict(self) -> dict:
        return {"state": self.state, "attempts": self.attempts, "seconds": self.seconds,
                "error": self.error, "gating": self.gating}


_WARMUPS: dict[str, Warmup] = {}
_REGISTRY_LOCK = threading.Lock()


def register(name: str, *, gating: bool = True) -> Warmup:
    with _REGISTRY_LOCK:
        warmup = _WARMUPS.get(name)
        if warmup is None:
            warmup = _WARMUPS[name] = Warmup(name=name, gating=gating)
        return warmup


def run(name: str, fn: Callable[[], object], *, gating: bool = True,
        delays: tuple[float, ...] = RETRY_DELAYS, sleep: Callable[[float], None] = time.sleep) -> Warmup:
    """Run ``fn`` now and retry it after each delay until it succeeds. Blocking: call in a thread."""
    warmup = register(name, gating=gating)
    for delay in (0.0, *delays):
        if delay:
            sleep(delay)
        with warmup._lock:
            warmup.state = "running"
            warmup.attempts += 1
        started = time.perf_counter()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - recorded, retried
            with warmup._lock:
                warmup.state = "failed"
                warmup.error = type(exc).__name__
                warmup.seconds = round(time.perf_counter() - started, 2)
                warmup.finished_once = True
            logger.warning("warmup %s failed (attempt %d)", name, warmup.attempts, exc_info=True)
            continue
        with warmup._lock:
            warmup.state = "ok"
            warmup.error = None
            warmup.seconds = round(time.perf_counter() - started, 2)
            warmup.finished_once = True
        logger.info("warmup %s done in %.2fs", name, warmup.seconds)
        return warmup
    return warmup


def start(name: str, fn: Callable[[], object], *, gating: bool = True) -> threading.Thread:
    """Run a warmup (with its retries) in a daemon thread."""
    register(name, gating=gating)
    thread = threading.Thread(target=run, args=(name, fn), kwargs={"gating": gating},
                              name=f"warmup-{name}", daemon=True)
    thread.start()
    return thread


def status() -> tuple[bool, dict]:
    """(ready, details). Ready when every gating warmup has finished at least once."""
    with _REGISTRY_LOCK:
        warmups = dict(_WARMUPS)
    ready = bool(warmups) and all(w.finished_once for w in warmups.values() if w.gating)
    return ready, {name: w.as_dict() for name, w in sorted(warmups.items())}


def reset() -> None:
    """Forget every warmup (tests)."""
    with _REGISTRY_LOCK:
        _WARMUPS.clear()
