"""The extraction cache: the model's reading of a search question, kept for a week.

Pages 2+ and repeat searches must not call the model again or charge the
model budget again; a failed or fallback reading must never be kept; the key
moves with the extractor version, the prompts and the model.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.api import guards
from recipe_wrangler.api.routers import generic
from recipe_wrangler.api.routers import recipes as R
from recipe_wrangler.schemas.models import RecipeSearchRequest
from recipe_wrangler.tools import extraction_cache as XC
from recipe_wrangler.tools import recipe_search_constraints as rsc
from recipe_wrangler.utils import recipe_cache


def _reading(**overrides: Any) -> dict[str, Any]:
    reading = rsc._empty_constraints()
    reading.update({"diet": ["vegan"], "dish_types": ["dessert"], "limit": 50})
    reading.update(overrides)
    return reading


class ModelExtractor:
    """Stands in for the real extractor, including its ``model_answered`` flag."""

    def __init__(self, reading: dict[str, Any] | None = None, *, answered: bool = True,
                 error: Exception | None = None, gate: threading.Event | None = None):
        self.reading = reading if reading is not None else _reading()
        self.answered = answered
        self.error = error
        self.gate = gate
        self.calls: list[str] = []

    def run_extract_constraints(self, question: str) -> dict[str, Any]:
        self.calls.append(question)
        if self.gate is not None:
            self.gate.wait(10)
        if self.error is not None:
            raise self.error
        return {"query_constraints": dict(self.reading), "steps": ["extract_constraints"],
                "model_answered": self.answered}


class FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.data.get(key)

    def setex(self, key, ttl, value):
        self.data[key] = value
        self.ttls[key] = ttl


@pytest.fixture(autouse=True)
def clean_cache(monkeypatch):
    for name in ("NLQ_CACHE_ENABLED", "NLQ_CACHE_TTL_S", "NLQ_CACHE_L1_SIZE", "NLQ_CACHE_L1_TTL_S"):
        monkeypatch.delenv(name, raising=False)
    XC.EXTRACTION_CACHE.clear()
    XC.prompt_fingerprint.cache_clear()
    yield
    XC.EXTRACTION_CACHE.clear()
    XC.prompt_fingerprint.cache_clear()


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(recipe_cache, "raw_cache_get", fake.get)
    monkeypatch.setattr(recipe_cache, "raw_cache_setex", fake.setex)
    monkeypatch.setattr(recipe_cache, "_is_enabled", lambda: True)
    return fake


@pytest.fixture
def wired(monkeypatch):
    state = SimpleNamespace(extractor=ModelExtractor(), es_calls=[], reports=[])

    def es(constraints):
        state.es_calls.append(constraints)
        return {"results": [{"recipe_id": "r1", "title": "Vegan mousse"}], "total": 7, "facets": {}}

    monkeypatch.setattr(R, "get_recipe_constraint_extractor", lambda: state.extractor)
    monkeypatch.setattr(R, "search_recipes_es", es)
    monkeypatch.setattr(R, "report_search", lambda **kw: state.reports.append(kw))
    monkeypatch.setattr(R, "_catalog_count", lambda: 7628)
    guards.MODEL_BUDGET.reset()
    yield state
    guards.MODEL_BUDGET.reset()


def _app() -> FastAPI:
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(R.router)
    return app


def _events(text: str) -> list[tuple[str, Any]]:
    out = []
    for block in text.split("\n\n"):
        if not block or block.startswith(":"):
            continue
        lines = dict(line.split(": ", 1) for line in block.split("\n"))
        out.append((lines["event"], json.loads(lines["data"])))
    return out


# ------------------------------------------------------------------- keys --

def test_the_question_is_normalised_for_the_key():
    assert XC.normalize_question("  Vegan\u00a0 PASTA\tbake ") == "vegan pasta bake"
    assert XC.normalize_question("ＶＥＧＡＮ") == "vegan"  # full-width folded by NFKC


def test_key_shape_and_what_moves_it(monkeypatch):
    key = XC.cache_key("Vegan  Pasta", source="groq", model="openai/gpt-oss-20b")
    assert key.startswith(f"nlq:v2:e{XC.EXTRACTOR_VERSION}.{XC.prompt_fingerprint()}:groq/openai/gpt-oss-20b:")
    assert "pasta" not in key.lower()  # only a hash of the question
    assert key == XC.cache_key("vegan pasta", source="GROQ", model="openai/gpt-oss-20b")
    assert key != XC.cache_key("vegan pizza", source="groq", model="openai/gpt-oss-20b")
    assert key != XC.cache_key("vegan pasta", source="groq", model="openai/gpt-oss-120b")
    assert key != XC.cache_key("vegan pasta", source="openrouter", model="openai/gpt-oss-20b")
    assert key != XC.cache_key("vegan pasta", source="groq", model="openai/gpt-oss-20b", temperature=0.7)

    monkeypatch.setattr(XC, "EXTRACTOR_VERSION", XC.EXTRACTOR_VERSION + 1)
    assert XC.cache_key("vegan pasta", source="groq", model="openai/gpt-oss-20b") != key


def test_a_prompt_change_moves_the_key_by_itself(monkeypatch):
    before = XC.cache_key("vegan pasta", source="groq", model="m")
    monkeypatch.setattr(rsc, "EXTRACT_CONSTRAINTS_HUMAN_PROMPT", rsc.EXTRACT_CONSTRAINTS_HUMAN_PROMPT + " ")
    XC.prompt_fingerprint.cache_clear()
    assert XC.cache_key("vegan pasta", source="groq", model="m") != before


def test_the_router_keys_by_the_configured_model(monkeypatch):
    settings = SimpleNamespace(search_llm_source="groq", search_main_model="openai/gpt-oss-20b",
                               search_temperature=0.0)
    monkeypatch.setattr(R, "get_settings", lambda: settings)
    first = R._reading_cache_key("soup")
    settings.search_main_model = "openai/gpt-oss-120b"
    assert R._reading_cache_key("soup") != first
    monkeypatch.setenv("NLQ_CACHE_ENABLED", "false")
    assert R._reading_cache_key("soup") is None


# -------------------------------------------------------------- the cache --

def test_l1_is_a_bounded_lru():
    cache = XC.ExtractionCache(max_entries=2, l1_ttl_s=60)
    cache.put("a", {"v": 1})
    cache.put("b", {"v": 2})
    assert cache.get_local("a") == {"v": 1}  # a is now the most recent
    cache.put("c", {"v": 3})
    assert cache.get_local("b") is None
    assert cache.get_local("a") == {"v": 1} and cache.get_local("c") == {"v": 3}
    assert len(cache) == 2


def test_l1_entries_expire(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(XC.time, "monotonic", lambda: clock[0])
    cache = XC.ExtractionCache(max_entries=10, l1_ttl_s=60)
    cache.put("a", {"v": 1})
    clock[0] += 59
    assert cache.get_local("a") == {"v": 1}
    clock[0] += 2
    assert cache.get_local("a") is None and len(cache) == 0


def test_l2_is_written_with_a_seven_day_ttl_and_read_back_into_l1(redis):
    cache = XC.ExtractionCache(max_entries=10, l1_ttl_s=60)
    cache.put("nlq:v2:k", {"diet": ["vegan"]})
    assert redis.ttls == {"nlq:v2:k": 7 * 24 * 3600}
    assert json.loads(redis.data["nlq:v2:k"]) == {"diet": ["vegan"]}

    other_pod = XC.ExtractionCache(max_entries=10, l1_ttl_s=60)
    assert other_pod.get_local("nlq:v2:k") is None
    assert other_pod.get_remote("nlq:v2:k") == {"diet": ["vegan"]}
    redis.data.clear()
    assert other_pod.get_local("nlq:v2:k") == {"diet": ["vegan"]}  # now in its L1


def test_the_ttl_can_be_configured(redis, monkeypatch):
    monkeypatch.setenv("NLQ_CACHE_TTL_S", "3600")
    XC.ExtractionCache().put("k", {"a": 1})
    assert redis.ttls["k"] == 3600


def test_a_slow_redis_is_skipped_for_a_while(redis, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(XC.time, "monotonic", lambda: clock[0])
    calls = []

    def slow_get(key):
        calls.append(key)
        clock[0] += 1.0  # the client's 1 s timeout
        return None

    monkeypatch.setattr(recipe_cache, "raw_cache_get", slow_get)
    cache = XC.ExtractionCache(max_entries=10, l1_ttl_s=600)
    assert cache.get("a") is None
    assert cache.get("b") is None and cache.get("c") is None
    assert calls == ["a"]  # one slow call, then L2 is paused
    cache.put("d", {"v": 1})
    assert "d" not in redis.data and cache.get_local("d") == {"v": 1}
    clock[0] += XC.L2_PAUSE_S
    cache.get("e")
    assert calls == ["a", "e"]  # tried again after the pause


def test_a_hit_is_a_fresh_copy():
    cache = XC.ExtractionCache(max_entries=10, l1_ttl_s=60)
    cache.put("k", {"diet": ["vegan"]})
    cache.get_local("k")["diet"].append("keto")
    assert cache.get_local("k") == {"diet": ["vegan"]}


def test_switched_off_it_neither_reads_nor_writes(redis, monkeypatch):
    monkeypatch.setenv("NLQ_CACHE_ENABLED", "false")
    cache = XC.ExtractionCache(max_entries=10, l1_ttl_s=60)
    cache.put("k", {"a": 1})
    assert redis.data == {} and len(cache) == 0
    assert cache.get("k") is None


def test_hits_and_misses_are_counted_in_the_log(redis, caplog):
    cache = XC.ExtractionCache(max_entries=10, l1_ttl_s=60)
    with caplog.at_level(logging.INFO, logger=XC.__name__):
        assert cache.get("k") is None
        cache.put("k", {"a": 1})
        assert cache.get("k") == {"a": 1}
    assert (cache.hits, cache.misses) == (1, 1)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("nlq_cache")]
    assert lines == ["nlq_cache miss tier=l2 hits=0 misses=1", "nlq_cache hit tier=l1 hits=1 misses=1"]


@pytest.mark.parametrize("result, stored", [
    ({"query_constraints": {"diet": ["vegan"]}, "model_answered": True}, True),
    ({"query_constraints": {"diet": ["vegan"], "unsupported_intent": "weather"}, "model_answered": True}, True),
    ({"query_constraints": {"diet": ["vegan"]}, "model_answered": False}, False),
    ({"query_constraints": {"diet": ["vegan"]}}, False),  # a stub that says nothing
    ({"query_constraints": None, "model_answered": True}, False),
    ("not a dict", False),
])
def test_only_a_real_model_answer_is_remembered(result, stored):
    assert XC.remember_reading("k", result) is stored
    assert (XC.EXTRACTION_CACHE.get_local("k") is not None) is stored


# ------------------------------------------- the extractor's own answer flag --

def _extractor(structured=None, json_chain=None) -> rsc.RecipeConstraintExtractor:
    extractor = object.__new__(rsc.RecipeConstraintExtractor)
    extractor._structured_extraction_enabled = structured is not None
    extractor.extract_constraints_chain = SimpleNamespace(invoke=structured)
    extractor.extract_constraints_json_chain = SimpleNamespace(invoke=json_chain)
    return extractor


def _raise(exc):
    def invoke(_):
        raise exc
    return invoke


def test_the_extractor_says_when_the_model_answered():
    answer = rsc.ExtractConstraintsOutput(search_intent="constraints", title_query=None, diet=["vegan"])
    structured = _extractor(structured=lambda _: answer)
    assert structured.run_extract_constraints("vegan soup")["model_answered"] is True

    json_fallback = _extractor(structured=_raise(RuntimeError("500")),
                               json_chain=lambda _: "Sure: " + json.dumps({"search_intent": "constraints", "title_query": None,
                                                                           "diet": ["vegan"]}))
    result = json_fallback.run_extract_constraints("vegan soup")
    assert result["model_answered"] is True and result["query_constraints"]["diet"] == ["vegan"]


@pytest.mark.parametrize("json_chain", [_raise(TimeoutError("timed out")), lambda _: "I cannot help"])
def test_an_outage_or_garbage_is_not_an_answer(json_chain):
    extractor = _extractor(structured=_raise(RuntimeError("connection refused")), json_chain=json_chain)
    result = extractor.run_extract_constraints("vegan soup under 30 minutes")
    assert result["model_answered"] is False
    # The heuristics still give the search something to work with.
    assert result["query_constraints"]["max_duration_minutes"] == 30


# ------------------------------------------------------ through the router --

def test_a_repeat_search_and_its_later_pages_skip_the_model(wired):
    async def go():
        first = await R.recipe_search(RecipeSearchRequest(question="vegan dessert"))
        again = await R.recipe_search(RecipeSearchRequest(question="Vegan  Dessert"))
        page2 = await R.recipe_search(RecipeSearchRequest(question="vegan dessert", offset=10, limit=10))
        return first, again, page2

    first, again, page2 = asyncio.run(go())
    assert wired.extractor.calls == ["vegan dessert"]
    assert first == again == page2
    # Same interpretation each time.
    assert [c.diet_tags for c in wired.es_calls] == [["vegan"]] * 3
    assert [c.offset for c in wired.es_calls] == [0, 0, 10]


def test_a_cached_question_is_not_charged(wired, monkeypatch):
    monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS", "1")
    with TestClient(_app()) as client:
        assert client.post("/recipes/search", json={"question": "pasta"}).status_code == 200
        page2 = client.post("/recipes/search", json={"question": "pasta", "offset": 10, "limit": 10})
        stream = client.post("/recipes/search/stream", json={"question": "PASTA"})
        fresh = client.post("/recipes/search/stream", json={"question": "soup"})
    assert page2.status_code == 200 and stream.status_code == 200
    assert fresh.status_code == 429  # a new question still needs budget
    assert wired.extractor.calls == ["pasta"]


def test_the_stream_reports_a_cached_reading(wired):
    with TestClient(_app()) as client:
        cold = _events(client.post("/recipes/search/stream", json={"question": "vegan dessert"}).text)
        warm = _events(client.post("/recipes/search/stream", json={"question": "vegan dessert"}).text)
    cold_done = next(d for n, d in cold if n == "step" and (d["id"], d["status"]) == ("understand", "done"))
    warm_done = next(d for n, d in warm if n == "step" and (d["id"], d["status"]) == ("understand", "done"))
    assert cold_done["cached"] is False
    assert warm_done["cached"] is True and warm_done["elapsed_ms"] == 0
    assert warm_done["understood"] == cold_done["understood"]
    assert [n for n, _ in warm][0] == "step" and [n for n, _ in warm][-2:] == ["results", "done"]
    assert warm[0][1]["id"] == "understand" and warm[0][1]["status"] == "running"
    assert len(wired.extractor.calls) == 1


@pytest.mark.parametrize("extractor", [
    ModelExtractor(answered=False),
    ModelExtractor(error=RuntimeError("connection refused")),
])
def test_failures_are_never_cached(wired, extractor):
    wired.extractor = extractor
    with TestClient(_app()) as client:
        client.post("/recipes/search", json={"question": "soup"})
        client.post("/recipes/search", json={"question": "soup"})
    assert extractor.calls == ["soup", "soup"]
    assert len(XC.EXTRACTION_CACHE) == 0


def test_another_pod_reads_the_shared_cache(wired, redis):
    asyncio.run(R.recipe_search(RecipeSearchRequest(question="vegan dessert")))
    assert any(key.startswith("nlq:v2:") for key in redis.data)
    XC.EXTRACTION_CACHE.clear()  # a fresh pod: nothing in its L1
    asyncio.run(R.recipe_search(RecipeSearchRequest(question="vegan dessert")))
    assert wired.extractor.calls == ["vegan dessert"]
    assert XC.EXTRACTION_CACHE.hits == 1


def test_a_reading_that_finishes_after_the_deadline_is_still_kept(wired, monkeypatch):
    gate = threading.Event()
    wired.extractor = ModelExtractor(gate=gate)
    monkeypatch.setenv("RW_SEARCH_STREAM_DEADLINE_S", "1")
    try:
        with TestClient(_app()) as client:
            timed_out = _events(client.post("/recipes/search/stream", json={"question": "soup"}).text)
    finally:
        gate.set()
    assert timed_out[-1][1]["code"] == "timeout"
    deadline = time.monotonic() + 3
    while not len(XC.EXTRACTION_CACHE) and time.monotonic() < deadline:
        time.sleep(0.02)
    wired.extractor = ModelExtractor()
    with TestClient(_app()) as client:
        retry = _events(client.post("/recipes/search/stream", json={"question": "soup"}).text)
    assert retry[-1][0] == "done"
    assert wired.extractor.calls == []  # the retry used the reading paid for before


def test_the_search_log_line_says_whether_the_reading_was_cached(wired, caplog):
    with caplog.at_level(logging.INFO, logger=R.logger.name):
        asyncio.run(R.recipe_search(RecipeSearchRequest(question="vegan dessert")))
        asyncio.run(R.recipe_search(RecipeSearchRequest(question="vegan dessert")))
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("recipe_search question=")]
    assert len(lines) == 2
    assert "cached=False" in lines[0] and "cached=True" in lines[1]
