"""The streamed recipe search (POST /recipes/search/stream) and the split behind it.

The contract is shared with the gateway and the UI: refusals stay HTTP
statuses, then ``step`` events (running → done, upserted by id), ``results``
(the exact /search body + relaxed + lexical_fallback), and ``done``, or a
final ``error``; every frame carries ``seq`` and ``search_id``; ``: keep-alive``
comments while quiet; a 45 s deadline; the run is cancelled when the client
goes away.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import threading
import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.api import guards, obs_context
from recipe_wrangler.api import sse
from recipe_wrangler.api.routers import generic
from recipe_wrangler.api.routers import recipes as R
from recipe_wrangler.schemas.models import RecipeSearchRequest
from recipe_wrangler.tools.es_recipe_search import ResultWindowExceededError
from recipe_wrangler.tools.extraction_cache import EXTRACTION_CACHE


# ------------------------------------------------------------------ helpers --

def _card(rid: str, title: str) -> dict[str, Any]:
    return {"recipe_id": rid, "title": title, "nutri_color": "green", "allergens": []}


def _constraints(**overrides: Any) -> dict[str, Any]:
    base = {
        "search_intent": "constraints",
        "title_query": None,
        "preferred_ingredients": [],
        "excluded_ingredients": [],
        "allergens": [],
        "diet": [],
        "dish_types": [],
        "sources": [],
        "cuisines": [],
        "moods": [],
        "flavor_profiles": [],
        "food_groups": [],
        "convenience": [],
        "nutrition_claims": [],
        "nutri_scores": [],
        "title_keywords": [],
        "max_duration_minutes": None,
        "min_servings": None,
        "limit": 10,
    }
    base.update(overrides)
    return base


class FakeExtractor:
    def __init__(self, constraints: dict[str, Any] | None = None, *, gate: threading.Event | None = None,
                 delay: float = 0.0, error: Exception | None = None):
        self.constraints = constraints if constraints is not None else _constraints(diet=["vegan"])
        self.gate = gate
        self.delay = delay
        self.error = error
        self.calls: list[str] = []

    def run_extract_constraints(self, question: str) -> dict[str, Any]:
        self.calls.append(question)
        if self.gate is not None:
            self.gate.wait(10)
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return {"query_constraints": dict(self.constraints)}


class FakeES:
    """search_recipes_es answering from a list of canned results, in order."""

    def __init__(self, *answers: Any):
        self.answers = list(answers) or [
            {"results": [_card("r1", "Vegan stew")], "total": 1, "facets": {"cuisines": [["greek", 1]]}}
        ]
        self.calls: list[Any] = []

    def __call__(self, constraints: Any) -> dict[str, Any]:
        self.calls.append(constraints)
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture
def wired(monkeypatch):
    """Patch the search's dependencies; returns a namespace to adjust per test."""

    class Wired:
        extractor = FakeExtractor()
        es = FakeES()
        reports: list[dict[str, Any]] = []
        catalog_calls = 0

    wired = Wired()
    wired.reports = []

    def catalog() -> int:
        wired.catalog_calls += 1
        return 7628

    monkeypatch.setattr(R, "get_recipe_constraint_extractor", lambda: wired.extractor)
    monkeypatch.setattr(R, "search_recipes_es", lambda c: wired.es(c))
    monkeypatch.setattr(R, "report_search", lambda **kw: wired.reports.append(kw))
    monkeypatch.setattr(R, "_catalog_count", catalog)
    monkeypatch.setattr(R, "_random_myplate_from_elastic", lambda limit=10: [{"recipe_id": "rand"}])
    guards.MODEL_BUDGET.reset()
    EXTRACTION_CACHE.clear()
    yield wired
    guards.MODEL_BUDGET.reset()
    EXTRACTION_CACHE.clear()


def _app(*, request_context: bool = False) -> FastAPI:
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(R.router)
    if request_context:
        app.add_middleware(obs_context.RequestContextMiddleware)
    return app


def _frames(text: str) -> list[tuple[str, Any]]:
    """Parse an SSE body into (event, data) pairs; comments become ('comment', text)."""
    frames: list[tuple[str, Any]] = []
    for block in text.split("\n\n"):
        if not block:
            continue
        if block.startswith(":"):
            frames.append(("comment", block[1:].strip()))
            continue
        event, data = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        frames.append((event, data))
    return frames


def _events(text: str) -> list[tuple[str, Any]]:
    return [frame for frame in _frames(text) if frame[0] != "comment"]


def _steps(events: list[tuple[str, Any]]) -> list[tuple[str, str]]:
    return [(data["id"], data["status"]) for name, data in events if name == "step"]


async def _run(payload: RecipeSearchRequest, *, with_step: bool):
    seen: list[tuple[str, str, dict[str, Any]]] = []

    def step(step_id, status, **fields):
        seen.append((step_id, status, fields))

    prepared = await R._prepare_recipe_search(payload, None)
    outcome = await R._run_recipe_search(payload, prepared, step if with_step else None)
    return outcome, seen


# --------------------------------------------- /search unchanged by the split --

_SCENARIOS = {
    "plain": dict(
        payload=dict(question="vegan stew"),
        constraints=_constraints(diet=["vegan"], preferred_ingredients=["lentils"]),
        es=[{"results": [_card("r1", "Vegan stew")], "total": 1, "facets": {"diet": [["vegan", 1]]}}],
    ),
    "personalised": dict(
        payload=dict(question="soup", exclude_allergens=["peanut"], diet_tags=["vegan"],
                     exclude_ingredients=["onion"], preferred_ingredients=["leek"], region="IE"),
        constraints=_constraints(dish_types=["soup"]),
        es=[{"results": [_card("r2", "Leek soup")], "total": 1, "facets": {}}],
    ),
    "title_keywords_relaxed": dict(
        payload=dict(question="spicy crunchy thing"),
        constraints=_constraints(title_keywords=["spicy", "crunchy"]),
        es=[{"results": [], "total": 0, "facets": {}},
            {"results": [_card("r3", "Spicy chickpeas")], "total": 1, "facets": {}}],
    ),
    "title_demoted": dict(
        payload=dict(question="vegetarian curry"),
        constraints=_constraints(search_intent="title_with_constraints", title_query="vegetarian curry",
                                 diet=["vegetarian"]),
        es=[{"results": [], "total": 0, "facets": {}},
            {"results": [], "total": 0, "facets": {}},
            {"results": [_card("r4", "Chana masala")], "total": 3914, "facets": {}}],
    ),
    "lexical_fallback": dict(
        payload=dict(question="pasta"),
        constraints=_constraints(),
        es=[{"results": [_card("r5", "Pasta al forno")], "total": 12, "facets": {}}],
    ),
    "filters_only": dict(
        payload=dict(question="", cuisines=["italian"], limit=5, offset=5),
        constraints=_constraints(),
        es=[{"results": [_card("r6", "Risotto")], "total": 40, "facets": {}}],
    ),
    "landing": dict(payload=dict(), constraints=_constraints(), es=[]),
}


@pytest.mark.parametrize("name", sorted(_SCENARIOS))
def test_search_body_is_identical_with_and_without_a_step_callback(wired, name):
    scenario = _SCENARIOS[name]
    payload = RecipeSearchRequest(**scenario["payload"])

    wired.extractor = FakeExtractor(scenario["constraints"])
    wired.es = FakeES(*scenario["es"])
    plain, _ = asyncio.run(_run(payload, with_step=False))
    plain_es_calls = [dataclasses.asdict(c) for c in wired.es.calls]
    plain_reports = [{k: v for k, v in r.items() if k != "latency_ms"} for r in wired.reports]
    assert wired.catalog_calls == 0  # /search makes no extra call

    wired.extractor = FakeExtractor(scenario["constraints"])
    wired.es = FakeES(*scenario["es"])
    wired.reports.clear()
    watched, seen = asyncio.run(_run(payload, with_step=True))

    assert json.dumps(watched.body).encode() == json.dumps(plain.body).encode()
    assert (watched.relaxed, watched.lexical_fallback) == (plain.relaxed, plain.lexical_fallback)
    assert [dataclasses.asdict(c) for c in wired.es.calls] == plain_es_calls
    assert [{k: v for k, v in r.items() if k != "latency_ms"} for r in wired.reports] == plain_reports
    assert seen and seen[0][:2] == ("understand", "running")

    # And the route returns exactly that body.
    wired.extractor = FakeExtractor(scenario["constraints"])
    wired.es = FakeES(*scenario["es"])
    route_body = asyncio.run(R.recipe_search(payload))
    assert json.dumps(route_body).encode() == json.dumps(plain.body).encode()


# ------------------------------------------------- the callback at each stage --

def test_steps_for_a_plain_question(wired):
    wired.extractor = FakeExtractor(_constraints(diet=["vegan"], dish_types=["dessert"],
                                                 max_duration_minutes=30, excluded_ingredients=["nuts"]))
    wired.es = FakeES({"results": [_card("r1", "Vegan mousse")], "total": 12, "facets": {}})
    outcome, seen = asyncio.run(_run(RecipeSearchRequest(question="vegan dessert under 30 min, no nuts"),
                                     with_step=True))

    assert [(s, st) for s, st, _ in seen] == [
        ("understand", "running"), ("understand", "done"), ("needs", "skipped"),
        ("search", "running"), ("search", "done"),
    ]
    understood = seen[1][2]["understood"]
    assert understood["intent"] == "constraints"
    assert understood["diet"] == ["vegan"]
    assert understood["dish_types"] == ["dessert"]
    assert understood["max_minutes"] == 30
    assert understood["excluded"] == ["nuts"]
    assert understood["lexical_fallback"] is False
    assert "title" not in understood and "min_servings" not in understood
    assert seen[1][2]["cached"] is False and isinstance(seen[1][2]["elapsed_ms"], int)
    assert seen[3][2] == {"catalog": 7628}
    assert seen[4][2]["count"] == 12
    assert outcome.relaxed is False


def test_the_needs_step_reports_the_callers_own_requirements(wired):
    wired.extractor = FakeExtractor(_constraints())
    payload = RecipeSearchRequest(question="soup", exclude_allergens=["peanut", "milk"],
                                  diet_tags=["vegan"], require_diet_tags=["gluten_free"],
                                  exclude_ingredients=["onion"])
    _, seen = asyncio.run(_run(payload, with_step=True))
    needs = [fields for s, st, fields in seen if s == "needs"]
    assert needs == [{"needs": {"allergens": 2, "diets": ["vegan", "gluten_free"], "excluded_ingredients": 1}}]
    assert [st for s, st, _ in seen if s == "needs"] == ["done"]
    # Profile diets are the caller's, not what the question said.
    understood = next(f for s, st, f in seen if (s, st) == ("understand", "done"))["understood"]
    assert understood["diet"] == []


def test_one_broaden_pass_when_title_keywords_find_nothing(wired):
    scenario = _SCENARIOS["title_keywords_relaxed"]
    wired.extractor = FakeExtractor(scenario["constraints"])
    wired.es = FakeES(*scenario["es"])
    outcome, seen = asyncio.run(_run(RecipeSearchRequest(**scenario["payload"]), with_step=True))
    assert [(s, st) for s, st, _ in seen][-4:] == [
        ("search", "running"), ("search", "done"), ("broaden", "running"), ("broaden", "done"),
    ]
    assert seen[-3][2]["count"] == 0 and seen[-1][2]["count"] == 1
    assert outcome.relaxed is True


def test_two_broaden_passes_when_the_title_is_dropped(wired):
    scenario = _SCENARIOS["title_demoted"]
    wired.extractor = FakeExtractor(scenario["constraints"])
    wired.es = FakeES(*scenario["es"])
    _, seen = asyncio.run(_run(RecipeSearchRequest(**scenario["payload"]), with_step=True))
    assert [(s, st) for s, st, _ in seen if s == "broaden"] == [
        ("broaden", "running"), ("broaden", "done"), ("broaden", "running"), ("broaden", "done"),
    ]
    assert [f["count"] for s, st, f in seen if (s, st) == ("broaden", "done")] == [0, 3914]
    understood = next(f for s, st, f in seen if (s, st) == ("understand", "done"))["understood"]
    assert understood["intent"] == "title_with_constraints"
    assert understood["title"] == "vegetarian curry"


def test_the_lexical_fallback_is_part_of_what_was_understood(wired):
    wired.extractor = FakeExtractor(_constraints())
    _, seen = asyncio.run(_run(RecipeSearchRequest(question="pasta"), with_step=True))
    understood = next(f for s, st, f in seen if (s, st) == ("understand", "done"))["understood"]
    assert understood["lexical_fallback"] is True and understood["title"] == "pasta"


def test_a_filter_only_search_skips_understanding(wired):
    _, seen = asyncio.run(_run(RecipeSearchRequest(question="", cuisines=["italian"]), with_step=True))
    assert [(s, st) for s, st, _ in seen][:2] == [("understand", "running"), ("understand", "skipped")]
    assert wired.extractor.calls == []


def test_the_landing_list_has_no_search_steps(wired):
    outcome, seen = asyncio.run(_run(RecipeSearchRequest(), with_step=True))
    assert [(s, st) for s, st, _ in seen] == [("understand", "running"), ("understand", "skipped")]
    assert outcome.body == {"results": [{"recipe_id": "rand"}]}


def test_a_failing_catalog_count_leaves_the_number_out(wired, monkeypatch):
    monkeypatch.setattr(R, "_catalog_count", lambda: None)
    _, seen = asyncio.run(_run(RecipeSearchRequest(question="soup"), with_step=True))
    assert next(f for s, st, f in seen if (s, st) == ("search", "running")) == {"catalog": None}
    assert R._step_event("search", "running", catalog=None).data == {
        "id": "search", "kind": "search", "status": "running",
        "label_key": "recipeWrangler.searchSteps.search.running",
    }


def test_a_broken_step_sink_never_breaks_the_search(wired):
    def broken(step_id, status, **fields):
        raise RuntimeError("sink")

    async def go():
        payload = RecipeSearchRequest(question="soup")
        prepared = await R._prepare_recipe_search(payload, None)
        return await R._run_recipe_search(payload, prepared, broken)

    assert asyncio.run(go()).body["total"] == 1


def test_the_catalog_count_is_cached(monkeypatch):
    calls = []

    class Entity:
        class es:
            @staticmethod
            def active_query():
                return {}

        def count(self, query):
            calls.append(query)
            return 7600

    monkeypatch.setattr(R, "recipe_entity", lambda: Entity())
    monkeypatch.setattr(R, "_catalog_count_cache", None)
    assert R._catalog_count() == 7600
    assert R._catalog_count() == 7600
    assert len(calls) == 1


# ----------------------------------------------------------- the stream route --

def test_stream_frames_and_order(wired):
    with TestClient(_app(request_context=True)) as client:
        response = client.post("/recipes/search/stream", json={"question": "vegan stew"},
                               headers={"X-Request-Id": "req-123"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert "\r\n" not in response.text

    events = _events(response.text)
    names = [name for name, _ in events]
    assert names[0] == "step" and events[0][1]["id"] == "understand" and events[0][1]["status"] == "running"
    assert names[-2:] == ["results", "done"]
    assert set(names[:-2]) == {"step"}
    assert _steps(events) == [
        ("understand", "running"), ("understand", "done"), ("needs", "skipped"),
        ("search", "running"), ("search", "done"),
    ]
    assert [data["seq"] for _, data in events] == list(range(1, len(events) + 1))
    assert {data["search_id"] for _, data in events} == {"req-123"}

    step = events[0][1]
    assert step["kind"] == "understand"
    assert step["label_key"] == "recipeWrangler.searchSteps.understand.running"

    results = events[-2][1]
    assert results["results"][0]["recipe_id"] == "r1"
    assert results["total"] == 1 and results["facets"] == {"cuisines": [["greek", 1]]}
    assert results["relaxed"] is False and results["lexical_fallback"] is False
    assert isinstance(events[-1][1]["elapsed_ms"], int)


def test_the_results_event_is_the_search_body(wired):
    app = _app()
    with TestClient(app) as client:
        body = client.post("/recipes/search", json={"question": "vegan stew", "region": "IE"}).json()
        wired.es = FakeES()
        streamed = _events(client.post("/recipes/search/stream",
                                       json={"question": "vegan stew", "region": "IE"}).text)
    results = dict(streamed[-2][1])
    for key in ("seq", "search_id", "relaxed", "lexical_fallback"):
        results.pop(key)
    assert results == body


def test_a_search_id_is_minted_without_a_request_id(wired):
    with TestClient(_app()) as client:
        events = _events(client.post("/recipes/search/stream", json={"question": "soup"}).text)
    ids = {data["search_id"] for _, data in events}
    assert len(ids) == 1 and len(ids.pop()) >= 16


def test_the_route_is_registered_under_the_api_prefix():
    from recipe_wrangler.api import main

    paths = main.app.openapi()["paths"]
    assert "post" in paths["/api/v1/recipes/search/stream"]
    assert "post" in paths["/api/v1/recipes/search"]


# ------------------------------------------------- refusals before the stream --

def test_validation_errors_are_http_422(wired):
    with TestClient(_app()) as client:
        response = client.post("/recipes/search/stream", json={"question": "x" * 1001})
    assert response.status_code == 422
    assert not response.headers["content-type"].startswith("text/event-stream")


def test_withdrawn_recipes_need_a_console_role_before_the_stream(wired):
    with TestClient(_app()) as client:
        member = client.post("/recipes/search/stream", json={"question": "soup", "include_disabled": True},
                             headers={"X-User-Sub": "u-1", "X-User-Roles": "member"})
        anonymous = client.post("/recipes/search/stream", json={"question": "soup", "include_disabled": True})
    assert member.status_code == 403
    assert anonymous.status_code == 401
    assert not member.headers["content-type"].startswith("text/event-stream")
    assert wired.extractor.calls == []


def test_the_model_budget_is_http_429_before_the_stream(wired, monkeypatch):
    monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS", "1")
    with TestClient(_app()) as client:
        first = client.post("/recipes/search/stream", json={"question": "pasta"})
        second = client.post("/recipes/search/stream", json={"question": "soup"})
        # A filter-only search calls no model and is not charged.
        filters = client.post("/recipes/search/stream", json={"question": "", "cuisines": ["italian"]})
    assert first.status_code == 200
    assert second.status_code == 429 and "retry-after" in second.headers
    assert not second.headers["content-type"].startswith("text/event-stream")
    assert filters.status_code == 200
    assert wired.extractor.calls == ["pasta"]


# --------------------------------------------------- failures after it opened --

def _error_of(client, payload) -> tuple[list[tuple[str, Any]], dict[str, Any]]:
    response = client.post("/recipes/search/stream", json=payload)
    assert response.status_code == 200
    events = _events(response.text)
    assert events[-1][0] == "error"
    assert "done" not in [name for name, _ in events] and "results" not in [name for name, _ in events]
    assert [data["seq"] for _, data in events] == list(range(1, len(events) + 1))
    return events, events[-1][1]


def test_an_elasticsearch_outage_is_an_error_event(wired):
    wired.es = FakeES(ConnectionError("Connection refused"))
    with TestClient(_app()) as client:
        events, error = _error_of(client, {"question": "soup"})
    assert error["code"] == "search_unavailable"
    assert error["status"] == 503 and error["retryable"] is True
    assert "refused" not in error["message"]  # generic wording
    assert _steps(events)[-1] == ("search", "running")
    assert wired.reports and wired.reports[-1]["filters"]["error"] == "ConnectionError"


def test_a_page_past_the_result_window_keeps_the_400_text(wired):
    wired.es = FakeES(ResultWindowExceededError("Requested page (offset 9990 + limit 20) is beyond the index's "
                                                "max_result_window; lower the offset."))
    with TestClient(_app()) as client:
        _, error = _error_of(client, {"question": "soup", "offset": 9990, "limit": 20})
        http = client.post("/recipes/search", json={"question": "soup", "offset": 9990, "limit": 20})
    assert error["code"] == "result_window"
    assert error["status"] == 400 and error["retryable"] is False
    assert error["message"] == http.json()["error"]["detail"]


def test_a_failed_extraction_is_an_error_event(wired):
    wired.extractor = FakeExtractor(error=RuntimeError("upstream service unavailable"))
    with TestClient(_app()) as client:
        events, error = _error_of(client, {"question": "soup"})
    assert error["code"] == "extractor_unavailable" and error["status"] == 503
    assert _steps(events) == [("understand", "running")]


def test_an_unexpected_failure_is_an_internal_error_event(wired, monkeypatch):
    def boom(card):
        raise KeyError("secret detail")

    monkeypatch.setattr(R, "_es_card", boom)
    with TestClient(_app()) as client:
        _, error = _error_of(client, {"question": "soup"})
    assert error == {**error, "code": "internal", "status": 500, "retryable": True}
    assert "secret" not in json.dumps(error)


# ---------------------------------------- deadline, heartbeat, disconnect --

def test_the_deadline_ends_the_stream_with_a_timeout(wired, monkeypatch):
    gate = threading.Event()
    wired.extractor = FakeExtractor(gate=gate)
    monkeypatch.setenv("RW_SEARCH_STREAM_DEADLINE_S", "1")
    monkeypatch.setenv("RW_SEARCH_STREAM_HEARTBEAT_S", "0.2")
    try:
        with TestClient(_app()) as client:
            started = time.monotonic()
            response = client.post("/recipes/search/stream", json={"question": "soup"})
            took = time.monotonic() - started
    finally:
        gate.set()
    frames = _frames(response.text)
    events = _events(response.text)
    assert _steps(events) == [("understand", "running")]
    assert events[-1] == ("error", {**events[-1][1], "code": "timeout", "status": 504, "retryable": True})
    assert ("comment", "keep-alive") in frames
    assert 0.9 <= took < 5
    assert wired.reports and wired.reports[-1]["filters"] == {"error": "timeout"}


def test_keep_alives_while_the_model_reads(wired, monkeypatch):
    wired.extractor = FakeExtractor(delay=0.35)
    monkeypatch.setenv("RW_SEARCH_STREAM_HEARTBEAT_S", "0.05")
    with TestClient(_app()) as client:
        text = client.post("/recipes/search/stream", json={"question": "soup"}).text
    frames = _frames(text)
    first_done = next(i for i, f in enumerate(frames) if f[0] == "step" and f[1]["status"] == "done")
    assert ("comment", "keep-alive") in frames[1:first_done]
    assert frames[-1][0] == "done"


def _asgi_request(path: str, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"host", b"test")],
        "client": ("127.0.0.1", 1234),
        "server": ("test", 80),
    }


def test_the_first_frame_is_immediate_and_a_disconnect_cancels_the_run(wired):
    """A real ASGI exchange: the first frame arrives while the model is still
    reading, and when the client goes away the search is cancelled."""
    gate = threading.Event()
    wired.extractor = FakeExtractor(gate=gate)
    app = _app()

    async def exchange():
        sent: list[dict[str, Any]] = []
        first_body = asyncio.Event()
        request = json.dumps({"question": "soup"}).encode()
        delivered = False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": request, "more_body": False}
            await first_body.wait()
            # Hang up while the model is reading the question.
            while not wired.extractor.calls:
                await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and message.get("body"):
                first_body.set()

        await asyncio.wait_for(app(_asgi_request("/recipes/search/stream", {}), receive, send), 5)
        return sent

    try:
        sent = asyncio.run(exchange())
    finally:
        gate.set()
    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 200
    bodies = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode()
    events = _events(bodies)
    assert _steps(events) == [("understand", "running")]  # sent while the model was still reading
    assert wired.extractor.calls == ["soup"]
    # The run was cancelled, not left to finish for nobody, and the dropped
    # search is on the record.
    assert wired.reports == [
        {**wired.reports[0], "filters": {"error": "abandoned"}, "first_pass": None, "final": None}
    ]
    assert wired.es.calls == []


# ------------------------------------------------------- sse_frames itself --

def _collect(gen) -> list[str]:
    async def go():
        return [frame async for frame in gen]

    return asyncio.run(go())


def _frames_kwargs(**overrides):
    kwargs = dict(
        heartbeat_seconds=10,
        deadline_seconds=5,
        on_error=lambda exc: sse.StreamEvent("error", {"code": "internal", "cause": type(exc).__name__}),
        on_timeout=lambda: sse.StreamEvent("error", {"code": "timeout"}),
        on_incomplete=lambda: sse.StreamEvent("error", {"code": "incomplete"}),
        stamp={"search_id": "s-1"},
    )
    kwargs.update(overrides)
    return kwargs


def test_sse_frames_stops_at_the_first_terminal_event():
    async def run(push):
        push(sse.StreamEvent("step", {"id": "a"}))
        push(sse.StreamEvent("done", {}))
        push(sse.StreamEvent("step", {"id": "late"}))

    frames = _collect(sse.sse_frames(run, **_frames_kwargs()))
    assert frames == [
        'event: step\ndata: {"seq": 1, "search_id": "s-1", "id": "a"}\n\n',
        'event: done\ndata: {"seq": 2, "search_id": "s-1"}\n\n',
    ]


def test_sse_frames_turns_a_failure_into_one_error():
    async def run(push):
        push(sse.StreamEvent("step", {"id": "a"}))
        raise ValueError("nope")

    events = _events("".join(_collect(sse.sse_frames(run, **_frames_kwargs()))))
    assert events == [("step", {"seq": 1, "search_id": "s-1", "id": "a"}),
                      ("error", {"seq": 2, "search_id": "s-1", "code": "internal", "cause": "ValueError"})]


def test_sse_frames_reports_a_run_that_ended_without_a_terminal_event():
    async def run(push):
        push(sse.StreamEvent("step", {"id": "a"}))

    events = _events("".join(_collect(sse.sse_frames(run, **_frames_kwargs()))))
    assert events[-1] == ("error", {"seq": 2, "search_id": "s-1", "code": "incomplete"})


def test_sse_frames_heartbeats_without_cancelling_the_run():
    async def run(push):
        await asyncio.sleep(0.3)
        push(sse.StreamEvent("done", {}))

    frames = _collect(sse.sse_frames(run, **_frames_kwargs(heartbeat_seconds=0.05)))
    assert frames.count(sse.SSE_HEARTBEAT_FRAME) >= 3
    assert frames[-1].startswith("event: done")


def test_sse_frames_deadline_cancels_the_run():
    cancelled = []

    async def run(push):
        push(sse.StreamEvent("step", {"id": "a"}))
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    async def go():
        frames = [f async for f in sse.sse_frames(run, **_frames_kwargs(heartbeat_seconds=0.05,
                                                                        deadline_seconds=0.2))]
        await asyncio.sleep(0.01)
        return frames

    frames = asyncio.run(go())
    assert _events("".join(frames))[-1] == ("error", {"seq": 2, "search_id": "s-1", "code": "timeout"})
    assert cancelled == [True]


def test_sse_frames_closing_the_stream_cancels_the_run():
    cancelled = []

    async def run(push):
        push(sse.StreamEvent("step", {"id": "a"}))
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    async def go():
        gen = sse.sse_frames(run, **_frames_kwargs())
        first = await gen.__anext__()
        await gen.aclose()  # what Starlette does when the client goes away
        await asyncio.sleep(0.01)
        return first

    assert asyncio.run(go()).startswith("event: step")
    assert cancelled == [True]
