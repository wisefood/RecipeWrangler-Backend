"""In-process limits on expensive work: concurrency gates and the model-call budget.

Two different questions, kept apart:

``ConcurrencyGate``
    How many of one kind of heavy request (a /profile run: parse, weights,
    profiling, annotation) may run at once. Beyond that the caller gets a 429
    with ``Retry-After`` straight away instead of queueing in the threadpool
    behind work it cannot see.

``ModelBudget``
    How many model calls the service makes, per caller and in total, per
    minute and per day. The gateway's guest budget only covers requests that
    come through the gateway; anything else on the cluster could call /profile
    or /search in a loop and use up the shared Groq quota (or, with the hosted
    paths on, money). This is a fail-fast cap on top of the hosted budget
    ledger, not a replacement for the provider-side key limit.

Both are per process. The service runs one uvicorn process in one pod; with
more, each would get the configured numbers on its own.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Iterator

from recipe_wrangler.api.exceptions import RateLimitError

logger = logging.getLogger(__name__)


def env_int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, default)).strip())
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        value = float(str(os.getenv(name, default)).strip())
    except ValueError:
        return default
    return value if math.isfinite(value) else default


class ConcurrencyGate:
    """At most ``limit`` holders at once; the next one is refused, not queued."""

    def __init__(self, name: str, env: str, default: int, retry_after: int = 5):
        self.name = name
        self._env = env
        self._default = default
        self._retry_after = retry_after
        self._lock = threading.Lock()
        self._active = 0

    @property
    def limit(self) -> int:
        return max(1, env_int(self._env, self._default))

    @property
    def active(self) -> int:
        return self._active

    def try_acquire(self) -> bool:
        with self._lock:
            if self._active >= self.limit:
                return False
            self._active += 1
            return True

    def release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)

    @contextmanager
    def slot(self) -> Iterator[None]:
        if not self.try_acquire():
            raise RateLimitError(
                detail=f"Too many {self.name} requests are running. Try again shortly.",
                retry_after=self._retry_after,
                extra={"title": "Busy"},
            )
        try:
            yield
        finally:
            self.release()


class _Window:
    """Timestamps of the calls charged inside a sliding window."""

    __slots__ = ("seconds", "events")

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.events: deque[tuple[float, int]] = deque()

    def used(self, now: float) -> int:
        cutoff = now - self.seconds
        while self.events and self.events[0][0] <= cutoff:
            self.events.popleft()
        return sum(units for _, units in self.events)

    def retry_after(self, now: float) -> int:
        if not self.events:
            return 1
        return max(1, int(math.ceil(self.events[0][0] + self.seconds - now)))


#: Per-caller windows kept at most; the oldest idle caller is dropped first.
MAX_TRACKED_CALLERS = 4096


class ModelBudget:
    """Sliding-window caps on model calls. A limit of 0 turns that cap off.

    Configuration (environment, read on every charge so a restart is not needed
    to change them in tests):

    - ``RW_MODEL_CALLS_PER_MINUTE``             all callers together (default 240)
    - ``RW_MODEL_CALLS_PER_MINUTE_PER_CALLER``  one signed-in caller (default 30)
    - ``RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS``   every caller with no identity,
      together: FoodChat's candidate client and anything else in the cluster
      (default 120)
    - ``RW_MODEL_CALLS_PER_DAY``                all callers, rolling 24 h (default 20000)
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._global_minute = _Window(60)
        self._global_day = _Window(86400)
        self._callers: dict[str, _Window] = {}

    def reset(self) -> None:
        with self._lock:
            self._global_minute = _Window(60)
            self._global_day = _Window(86400)
            self._callers.clear()

    def _caller_window(self, key: str) -> _Window:
        window = self._callers.pop(key, None) or _Window(60)
        self._callers[key] = window  # most recently used last
        while len(self._callers) > MAX_TRACKED_CALLERS:
            self._callers.pop(next(iter(self._callers)))
        return window

    def check(self, caller_key: str | None, units: int = 1, *, feature: str = "model",
              now: float | None = None) -> None:
        """Charge ``units`` model calls to ``caller_key``; raise 429 when a cap is reached."""
        if units <= 0:
            return
        now = time.monotonic() if now is None else now
        anonymous = not caller_key
        key = caller_key or "anonymous"
        per_caller_limit = env_int(
            "RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS" if anonymous else "RW_MODEL_CALLS_PER_MINUTE_PER_CALLER",
            120 if anonymous else 30,
        )
        limits = (
            ("caller_minute", per_caller_limit, None),
            ("global_minute", env_int("RW_MODEL_CALLS_PER_MINUTE", 240), self._global_minute),
            ("global_day", env_int("RW_MODEL_CALLS_PER_DAY", 20000), self._global_day),
        )
        with self._lock:
            windows = []
            for name, limit, window in limits:
                window = window or self._caller_window(key)
                windows.append(window)
                if limit > 0 and window.used(now) + units > limit:
                    retry = window.retry_after(now)
                    logger.warning("model budget: %s cap reached for %s (feature %s)",
                                   name, "anonymous" if anonymous else "a caller", feature)
                    raise RateLimitError(
                        detail="Too many requests that need the language model right now. Try again later.",
                        retry_after=retry,
                        extra={"title": "ModelBudgetExceeded", "cap": name},
                    )
            for window in windows:
                window.events.append((now, units))


MODEL_BUDGET = ModelBudget()


def charge_model_calls(caller, units: int = 1, *, feature: str) -> None:
    """Charge a request's model calls to its caller (a ``Caller`` or None)."""
    key = None
    if caller is not None:
        key = getattr(caller, "sub", None) or getattr(caller, "member", None)
    MODEL_BUDGET.check(key, units, feature=feature)


async def wait_for_model_budget(key: str, units: int = 1, *, feature: str, max_wait: float = 600.0) -> None:
    """Batch work (a source import) waits for budget instead of failing.

    Interactive callers get a 429 at once; a batch run sleeps until its share
    frees up, so it yields to people instead of competing with them.
    """
    import asyncio

    waited = 0.0
    while True:
        try:
            MODEL_BUDGET.check(key, units, feature=feature)
            return
        except RateLimitError as exc:
            pause = float(exc.headers.get("Retry-After", "5") or 5)
            if waited + pause > max_wait:
                raise
            await asyncio.sleep(pause)
            waited += pause


#: One /profile run is the heaviest request this service has: an LLM parse,
#: weight estimation, profiling against the composition tables, an annotation
#: call. Four at a time keeps the threadpool free for everything else.
PROFILE_GATE = ConcurrencyGate("recipe analysis", "RW_PROFILE_CONCURRENCY", 4)
