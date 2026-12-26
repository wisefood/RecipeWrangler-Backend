"""Cache of the model's reading of a recipe-search question.

Every natural-language search starts with one model call that turns the
question into search constraints, and every page of the same search used to
repeat it: page 2 of "vegan desserts" re-ran the model, waited for it again,
and charged the caller's model budget again. The reading does not depend on
who asks or on which page they want, so it is cached:

- L1: in this process, a bounded LRU (``NLQ_CACHE_L1_SIZE`` entries, each kept
  ``NLQ_CACHE_L1_TTL_S``), so a hit costs no network at all;
- L2: Redis, through the recipe-cache helpers (db 7, ``RECIPE_CACHE_ENABLED``),
  under its own ``nlq:v2:`` prefix, for ``NLQ_CACHE_TTL_S`` (7 days), so every
  pod shares what any pod has read.

The key is a hash of the normalised question plus everything that changes
the answer: the extractor version (bump ``EXTRACTOR_VERSION`` when the code
that post-processes a reading changes), a fingerprint of the prompts and the
output schema (a prompt or vocabulary edit invalidates the cache by itself),
and the provider and model. The question goes into the key only as a hash.

Only a real answer is stored: the extractor reports whether a model answered
(``model_answered``), and an outage, a timeout or an unparsable reply, which
the extractor turns into empty constraints plus regex guesses, is never kept.
A reading that says the question is not about recipes (``unsupported_intent``)
is a real answer and is kept like any other.

What is stored is the model's reading as the extractor returned it. The
search reconciles it with the question each time it is used (a food group the
question rules out is never required, see ``food_group_reconciliation``), so
a reading cached before a reconciliation rule existed is corrected on read.

The search replaced by this had the same cache (``nlq:constraints:*``) until
it was removed with the Neo4j backend in f0e9e86 (July 2026).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import unicodedata
from collections import OrderedDict
from functools import lru_cache
from typing import Any, Mapping

from recipe_wrangler.utils import recipe_cache

logger = logging.getLogger(__name__)

#: Bump when the code that turns a model reply into ``query_constraints``
#: changes what a cached reading would become (heuristics, normalisation,
#: clamping). Prompt, schema and vocabulary changes need no bump: they are in
#: the fingerprint. Neither does ``tools.food_group_reconciliation``: the
#: search applies it to every reading it uses, cached or fresh, and it is never
#: part of the stored value.
EXTRACTOR_VERSION = 1

KEY_PREFIX = "nlq:v2:"

DEFAULT_TTL_S = 7 * 24 * 3600
DEFAULT_L1_SIZE = 1024
DEFAULT_L1_TTL_S = 3600

#: An L2 call slower than this means Redis is in trouble (a healthy one
#: answers in about a millisecond; the client gives up after 1 s). L2 is then
#: skipped for ``L2_PAUSE_S``, so an outage costs one slow call per pause, not
#: a second on every search.
L2_SLOW_S = 0.5
L2_PAUSE_S = 30.0


def _env_int(name: str, default: int, minimum: int) -> int:
    try:
        return max(minimum, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def enabled() -> bool:
    return (os.getenv("NLQ_CACHE_ENABLED", "true") or "true").strip().lower() not in {
        "0", "false", "no", "off",
    }


def ttl_seconds() -> int:
    return _env_int("NLQ_CACHE_TTL_S", DEFAULT_TTL_S, 60)


def normalize_question(question: str) -> str:
    """The question as the cache sees it: case, width and spacing folded away.

    Everything the extractor does with the question is case-insensitive
    (heuristics, facet checks, the model's reading), so "Vegan  Pasta" and
    "vegan pasta" share an entry.
    """
    text = unicodedata.normalize("NFKC", str(question or ""))
    return " ".join(text.casefold().split())


@lru_cache(maxsize=1)
def prompt_fingerprint() -> str:
    """A short hash of every prompt, the schema text and the output model.

    The allowed facet values are rendered into the prompts, so a vocabulary
    change moves this too.
    """
    from recipe_wrangler.tools import recipe_search_constraints as rsc

    parts = [
        rsc.EXTRACT_CONSTRAINTS_SYSTEM_PROMPT,
        rsc.EXTRACT_CONSTRAINTS_HUMAN_PROMPT,
        rsc.EXTRACT_CONSTRAINTS_JSON_SYSTEM_PROMPT,
        rsc.EXTRACT_CONSTRAINTS_JSON_HUMAN_PROMPT,
        rsc.EXTRACT_CONSTRAINTS_SCHEMA_CONTEXT,
        json.dumps(rsc.ExtractConstraintsOutput.model_json_schema(), sort_keys=True),
    ]
    digest = hashlib.sha256("\x1e".join(parts).encode("utf-8")).hexdigest()
    return digest[:12]


def cache_key(question: str, *, source: str, model: str, temperature: float = 0.0) -> str:
    question_hash = hashlib.sha256(normalize_question(question).encode("utf-8")).hexdigest()
    reader = f"{str(source or '').strip().lower()}/{str(model or '').strip()}"
    if temperature:
        reader += f"@t{temperature:g}"
    return f"{KEY_PREFIX}e{EXTRACTOR_VERSION}.{prompt_fingerprint()}:{reader}:{question_hash}"


class ExtractionCache:
    """L1 (in-process LRU with a TTL) over L2 (Redis). Thread-safe; never raises."""

    def __init__(self, max_entries: int | None = None, l1_ttl_s: float | None = None):
        self._max_entries = max_entries
        self._l1_ttl_s = l1_ttl_s
        self._entries: "OrderedDict[str, tuple[float, str]]" = OrderedDict()
        self._lock = threading.Lock()
        self._l2_paused_until = 0.0
        self.hits = 0
        self.misses = 0
        self.stores = 0

    # -- configuration, read at call time so it can change without a restart --
    def _capacity(self) -> int:
        if self._max_entries is not None:
            return self._max_entries
        return _env_int("NLQ_CACHE_L1_SIZE", DEFAULT_L1_SIZE, 1)

    def _local_ttl(self) -> float:
        if self._l1_ttl_s is not None:
            return self._l1_ttl_s
        return float(_env_int("NLQ_CACHE_L1_TTL_S", DEFAULT_L1_TTL_S, 1))

    # -- L1 ------------------------------------------------------------------
    def _local_get(self, key: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires, payload = entry
            if expires <= now:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return payload

    def _local_put(self, key: str, payload: str) -> None:
        expires = time.monotonic() + self._local_ttl()
        capacity = self._capacity()
        with self._lock:
            self._entries[key] = (expires, payload)
            self._entries.move_to_end(key)
            while len(self._entries) > capacity:
                self._entries.popitem(last=False)

    @staticmethod
    def _decode(payload: str | None) -> dict[str, Any] | None:
        if not payload:
            return None
        try:
            value = json.loads(payload)
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    # -- L2 ------------------------------------------------------------------
    def _l2_available(self) -> bool:
        return time.monotonic() >= self._l2_paused_until

    def _l2_call(self, call, *args):
        """Run one Redis helper call; a slow one pauses L2 for a while."""
        if not self._l2_available():
            return None
        started = time.monotonic()
        try:
            return call(*args)
        finally:
            took = time.monotonic() - started
            if took > L2_SLOW_S:
                self._l2_paused_until = time.monotonic() + L2_PAUSE_S
                logger.warning(
                    "nlq_cache Redis took %.1fs; using only the in-process cache for %.0fs",
                    took, L2_PAUSE_S,
                )

    def _count(self, outcome: str, tier: str) -> None:
        with self._lock:
            if outcome == "hit":
                self.hits += 1
            else:
                self.misses += 1
            hits, misses = self.hits, self.misses
        logger.info("nlq_cache %s tier=%s hits=%d misses=%d", outcome, tier, hits, misses)

    # -- public --------------------------------------------------------------
    def get_local(self, key: str) -> dict[str, Any] | None:
        """An L1 hit, or None. No I/O: safe on the event loop."""
        if not enabled():
            return None
        value = self._decode(self._local_get(key))
        if value is not None:
            self._count("hit", "l1")
        return value

    def get_remote(self, key: str) -> dict[str, Any] | None:
        """An L2 hit (copied into L1), or None. Blocking: run it in a thread."""
        if not enabled():
            return None
        payload = self._l2_call(recipe_cache.raw_cache_get, key)
        value = self._decode(payload)
        if value is None:
            remote = recipe_cache._is_enabled() and self._l2_available()
            self._count("miss", "l2" if remote else "l1")
            return None
        self._local_put(key, payload)  # type: ignore[arg-type]
        self._count("hit", "l2")
        return value

    def get(self, key: str) -> dict[str, Any] | None:
        """L1, then L2. Blocking (L2): run it in a thread."""
        return self.get_local(key) or self.get_remote(key)

    def put(self, key: str, reading: Mapping[str, Any]) -> None:
        """Keep a reading in L1 and L2. Blocking (L2): run it in a thread."""
        if not enabled():
            return
        try:
            payload = json.dumps(dict(reading), ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            logger.warning("nlq_cache reading not serialisable; not stored")
            return
        self._local_put(key, payload)
        self._l2_call(recipe_cache.raw_cache_setex, key, ttl_seconds(), payload)
        with self._lock:
            self.stores += 1

    def clear(self) -> None:
        """Forget L1 and the counters (tests; L2 expires by itself)."""
        with self._lock:
            self._entries.clear()
            self.hits = self.misses = self.stores = 0
            self._l2_paused_until = 0.0

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


EXTRACTION_CACHE = ExtractionCache()


def remember_reading(key: str | None, result: Any) -> bool:
    """Store an extractor result's reading when, and only when, a model gave it.

    ``result`` is what ``RecipeConstraintExtractor.run_extract_constraints``
    returns; anything without ``model_answered: True`` (a fallback, a stub) is
    left alone. Returns whether it was stored.
    """
    if not key or not isinstance(result, Mapping) or result.get("model_answered") is not True:
        if key and isinstance(result, Mapping):
            logger.info("nlq_cache not stored: no model answer (fallback reading)")
        return False
    reading = result.get("query_constraints")
    if not isinstance(reading, Mapping):
        return False
    EXTRACTION_CACHE.put(key, reading)
    return True
