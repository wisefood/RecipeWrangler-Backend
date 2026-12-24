"""Service-level hardening: readiness, limits, timeouts, logs and errors.

RW-3  /health answers while heavy requests run.
RW-5  oversized bodies are refused before they are read whole.
RW-6  /ready gates on the startup warmups; failed warmups are retried.
RW-7  timeouts on Postgres, Neo4j and the model clients.
RW-8  an in-service cap on model calls, per caller and in total.
RW-9  no DDL from a request.
RW-10 no allergens, diets or request bodies in the logs.
RW-12 request ids kept on 500s; CORS does not reflect any origin with credentials.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from recipe_wrangler.api import guards, readiness
from recipe_wrangler.api.exceptions import RateLimitError


# --------------------------------------------------------------- RW-3 ----
def test_health_answers_while_a_profile_runs(monkeypatch):
    """A /profile run used to block the only event loop, /health included."""
    from recipe_wrangler.api.routers import generic, health, recipes as R

    gate = threading.Event()
    entered = threading.Event()

    class SlowChain:
        @staticmethod
        def invoke(payload):
            entered.set()
            assert gate.wait(10)
            return {"title": "t", "ingredient_names": [], "ingredients": [], "profiling_totals": {}}

    monkeypatch.setattr(R, "Recipe_Profiling_Chain", SlowChain)
    monkeypatch.setattr(R, "_analysis_allergen_fields",
                        lambda names, original_lines=None: {"allergens": [], "allergen_evidence": []})
    guards.MODEL_BUDGET.reset()
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(health.router)
    app.include_router(R.router)

    async def scenario():
        import httpx

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            profile = asyncio.create_task(client.post("/recipes/profile", json={"raw_recipe": "x", "annotate": False}))
            while not entered.is_set():
                await asyncio.sleep(0.01)
            started = time.perf_counter()
            health_response = await client.get("/health")
            elapsed = time.perf_counter() - started
            gate.set()
            profile_response = await profile
        return health_response, elapsed, profile_response

    health_response, elapsed, profile_response = asyncio.run(scenario())
    assert health_response.status_code == 200
    assert elapsed < 2.0
    assert profile_response.status_code == 200


def test_profile_concurrency_is_capped_with_a_429(monkeypatch):
    gate = guards.ConcurrencyGate("test", "RW_TEST_GATE", 1, retry_after=7)
    with gate.slot():
        with pytest.raises(RateLimitError) as err:
            with gate.slot():
                pass
    assert err.value.headers["Retry-After"] == "7"
    with gate.slot():  # released
        pass


# --------------------------------------------------------------- RW-5 ----
class _Echo(BaseModel):
    text: str


def _body_app():
    from recipe_wrangler.api.body_limit import BodySizeLimitMiddleware
    from recipe_wrangler.api.routers import generic

    app = FastAPI()
    generic.install_error_handler(app)
    app.add_middleware(BodySizeLimitMiddleware)

    @app.post("/echo")
    def echo(payload: _Echo):
        return {"n": len(payload.text)}

    return app


def test_a_body_over_the_limit_is_refused_with_413(monkeypatch):
    monkeypatch.setenv("RW_MAX_BODY_BYTES", "2048")
    with TestClient(_body_app()) as client:
        assert client.post("/echo", json={"text": "a" * 100}).status_code == 200
        response = client.post("/echo", json={"text": "a" * 5000})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request/too_large"


def test_a_chunked_body_over_the_limit_is_refused(monkeypatch):
    monkeypatch.setenv("RW_MAX_BODY_BYTES", "2048")

    def chunks():
        yield b'{"text": "'
        for _ in range(10):
            yield b"a" * 500
        yield b'"}'

    with TestClient(_body_app()) as client:
        response = client.post("/echo", content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413


# --------------------------------------------------------------- RW-6 ----
class TestReadiness:
    @pytest.fixture(autouse=True)
    def clean(self):
        readiness.reset()
        yield
        readiness.reset()

    def _client(self):
        from recipe_wrangler.api.routers import health

        app = FastAPI()
        app.include_router(health.router)
        return TestClient(app)

    def test_not_ready_until_every_gating_warmup_has_finished(self):
        readiness.register("search_app")
        readiness.register("simulate_usage", gating=False)
        response = self._client().get("/ready")
        assert response.status_code == 503
        assert response.headers["Retry-After"] == "10"
        readiness.run("search_app", lambda: None)
        response = self._client().get("/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["warmups"]["search_app"]["state"] == "ok"
        # The usage count is reported but does not gate.
        assert body["warmups"]["simulate_usage"]["state"] == "pending"

    def test_a_failed_warmup_is_retried_and_reported(self):
        attempts = []
        pauses = []

        def flaky():
            attempts.append(1)
            if len(attempts) < 3:
                raise ConnectionError("db not up yet")

        warmup = readiness.run("schema", flaky, delays=(1.0, 2.0, 3.0), sleep=pauses.append)
        assert warmup.state == "ok" and warmup.attempts == 3
        assert pauses == [1.0, 2.0]

    def test_a_warmup_that_keeps_failing_still_lets_the_pod_serve(self):
        def broken():
            raise RuntimeError("no key")

        readiness.run("search_app", broken, delays=(), sleep=lambda s: None)
        response = self._client().get("/ready")
        assert response.status_code == 200
        assert response.json()["warmups"]["search_app"] == {
            "state": "failed", "attempts": 1, "seconds": response.json()["warmups"]["search_app"]["seconds"],
            "error": "RuntimeError", "gating": True}

    def test_health_stays_a_static_liveness_check(self):
        assert self._client().get("/health").json() == {"status": "ok"}


def test_a_missing_offline_flag_is_warned_about(monkeypatch):
    from recipe_wrangler.api import main

    messages = []

    class Capture(logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    handler = Capture()
    logging.getLogger(main.__name__).addHandler(handler)
    try:
        monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
        main._warn_if_hub_online()
        monkeypatch.setenv("HF_HUB_OFFLINE", "1")
        main._warn_if_hub_online()
    finally:
        logging.getLogger(main.__name__).removeHandler(handler)
    assert len(messages) == 1 and "HF_HUB_OFFLINE" in messages[0]


# --------------------------------------------------------------- RW-7 ----
def test_postgres_connections_carry_a_statement_timeout(monkeypatch):
    from recipe_wrangler.utils import nutrition_postgres as N

    monkeypatch.delenv("NUTRITION_STATEMENT_TIMEOUT_MS", raising=False)
    assert N._connect_args()["options"] == "-c statement_timeout=60000"
    monkeypatch.setenv("NUTRITION_STATEMENT_TIMEOUT_MS", "0")
    assert "options" not in N._connect_args()


def test_neo4j_sessions_apply_a_transaction_timeout(monkeypatch):
    from recipe_wrangler.utils import neo4j_utils as U

    seen = {}

    class FakeSession:
        def run(self, query, parameters=None, **kw):
            seen["run"] = query

        def execute_read(self, work, *a, **kw):
            seen["read_timeout"] = getattr(work, "timeout", None)
            return work("tx")

        def execute_write(self, work, *a, **kw):
            seen["write_timeout"] = getattr(work, "timeout", None)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setenv("NEO4J_TX_TIMEOUT_SECONDS", "12")
    session = U._TimedSession(FakeSession(), U.transaction_timeout())
    with session as s:
        s.run("MATCH (n) RETURN n")
        assert s.execute_read(lambda tx: tx + "!") == "tx!"
        s.execute_write(lambda tx: None)
    assert seen["run"].timeout == 12
    assert seen["read_timeout"] == 12 and seen["write_timeout"] == 12
    monkeypatch.setenv("NEO4J_TX_TIMEOUT_SECONDS", "0")
    assert U.transaction_timeout() is None


def test_model_clients_are_built_with_a_timeout_and_few_retries(monkeypatch):
    from recipe_wrangler.utils.llm_limits import llm_max_retries, llm_timeout

    monkeypatch.delenv("RW_LLM_TIMEOUT_S", raising=False)
    monkeypatch.delenv("RW_LLM_MAX_RETRIES", raising=False)
    assert llm_timeout() == 30.0 and llm_max_retries() == 1
    from recipe_wrangler.tools import parse_recipe_tool

    monkeypatch.setenv("WEIGHT_LLM_SOURCE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    llm, _method = parse_recipe_tool._parser_llm("openai/gpt-oss-20b")
    assert llm.request_timeout == 30.0 and llm.max_retries == 1


def test_annotation_retries_are_bounded(monkeypatch):
    from recipe_wrangler.catalog import annotation

    calls, pauses = [], []

    class Broken:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def invoke(self, messages):
            raise RuntimeError("429")

    import langchain_groq

    monkeypatch.setattr(langchain_groq, "ChatGroq", Broken)
    monkeypatch.setattr(annotation.time, "sleep", pauses.append)
    with pytest.raises(RuntimeError):
        annotation.suggest(title="Soup", ingredients=["water"])
    assert calls[0]["max_retries"] == 0 and calls[0]["timeout"] == 30.0
    assert pauses == [1]  # two attempts, one short pause: not four with up to 8 s


# --------------------------------------------------------------- RW-8 ----
class TestModelBudget:
    @pytest.fixture(autouse=True)
    def clean(self, monkeypatch):
        guards.MODEL_BUDGET.reset()
        for name in ("RW_MODEL_CALLS_PER_MINUTE", "RW_MODEL_CALLS_PER_MINUTE_PER_CALLER",
                     "RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS", "RW_MODEL_CALLS_PER_DAY"):
            monkeypatch.delenv(name, raising=False)
        yield
        guards.MODEL_BUDGET.reset()

    def test_one_caller_is_capped_without_affecting_another(self, monkeypatch):
        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_PER_CALLER", "2")
        guards.MODEL_BUDGET.check("alice", now=0)
        guards.MODEL_BUDGET.check("alice", now=1)
        with pytest.raises(RateLimitError) as err:
            guards.MODEL_BUDGET.check("alice", now=2)
        assert err.value.status_code == 429 and int(err.value.headers["Retry-After"]) >= 1
        guards.MODEL_BUDGET.check("bob", now=2)
        guards.MODEL_BUDGET.check("alice", now=61)  # the window slid

    def test_anonymous_callers_share_one_bucket(self, monkeypatch):
        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS", "1")
        guards.MODEL_BUDGET.check(None, now=0)
        with pytest.raises(RateLimitError):
            guards.MODEL_BUDGET.check(None, now=1)

    def test_the_global_minute_and_day_caps(self, monkeypatch):
        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE", "3")
        for who in ("a", "b", "c"):
            guards.MODEL_BUDGET.check(who, now=0)
        with pytest.raises(RateLimitError) as err:
            guards.MODEL_BUDGET.check("d", now=0)
        assert err.value.extra["cap"] == "global_minute"
        guards.MODEL_BUDGET.reset()
        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE", "0")  # off
        monkeypatch.setenv("RW_MODEL_CALLS_PER_DAY", "2")
        guards.MODEL_BUDGET.check("a", units=2, now=0)
        with pytest.raises(RateLimitError) as err:
            guards.MODEL_BUDGET.check("b", now=3600)
        assert err.value.extra["cap"] == "global_day"

    def test_a_refused_call_is_not_charged(self, monkeypatch):
        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_PER_CALLER", "1")
        guards.MODEL_BUDGET.check("a", now=0)
        for _ in range(3):
            with pytest.raises(RateLimitError):
                guards.MODEL_BUDGET.check("a", now=1)
        guards.MODEL_BUDGET.check("a", now=61)

    def test_the_search_route_charges_the_question(self, monkeypatch):
        from recipe_wrangler.api.routers import generic, recipes as R

        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS", "1")

        class Extractor:
            def run_extract_constraints(self, question):
                return {"query_constraints": {}}

        monkeypatch.setattr(R, "get_recipe_constraint_extractor", lambda: Extractor())
        monkeypatch.setattr(R, "search_recipes_es", lambda c: {"results": [], "total": 0})
        monkeypatch.setattr(R, "report_search", lambda **kw: None)
        app = FastAPI()
        generic.install_error_handler(app)
        app.include_router(R.router)
        with TestClient(app) as client:
            assert client.post("/recipes/search", json={"question": "pasta"}).status_code == 200
            assert client.post("/recipes/search", json={"question": "soup"}).status_code == 429
            # A filter-only search calls no model and is not charged.
            assert client.post("/recipes/search", json={"question": "", "cuisines": ["italian"]}).status_code == 200

    def test_a_batch_import_waits_for_budget_instead_of_failing(self, monkeypatch):
        monkeypatch.setenv("RW_MODEL_CALLS_PER_MINUTE_PER_CALLER", "1")
        guards.MODEL_BUDGET.check("ingest:x")
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            guards.MODEL_BUDGET.reset()

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)
        asyncio.run(guards.wait_for_model_budget("ingest:x", feature="ingest"))
        assert sleeps and sleeps[0] >= 1


# --------------------------------------------------------------- RW-9 ----
def test_a_trace_write_runs_no_ddl(monkeypatch):
    from recipe_wrangler.utils import nutrition_postgres as N

    statements = []

    class Result:
        rowcount = 1

        def first(self):
            return (1,)

    class Conn:
        def execute(self, statement, params=None):
            statements.append(str(statement))
            return Result()

        def begin(self):
            return self

        def begin_nested(self):
            return self

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class Engine:
        def connect(self):
            return Conn()

    monkeypatch.setattr(N, "get_engine", lambda: Engine())
    monkeypatch.setattr(N, "_PROFILES_TABLE_READY", False)
    import recipe_wrangler.repositories.matching_store as store

    monkeypatch.setattr(store, "persist_profile_record", lambda conn, record: None)
    N.upsert_recipe_profiling_trace({"recipe_id": "r1", "nutrition_source": "irish"})
    ddl = [s for s in statements if any(word in s.upper() for word in ("CREATE ", "ALTER ", "DROP "))]
    assert ddl == []
    assert any("pg_index" in s for s in statements)  # a read-only probe instead
    assert any("INSERT INTO" in s for s in statements)


def test_startup_ddl_can_be_left_to_migrations(monkeypatch):
    from recipe_wrangler.utils import schema_setup

    called = []
    import recipe_wrangler.utils.nutrition_postgres as N

    monkeypatch.setattr(N, "ensure_profiles_table", lambda: called.append("profiles"))
    monkeypatch.setenv("RW_STARTUP_DDL", "0")
    schema_setup.ensure_schema()
    assert called == []


# -------------------------------------------------------------- RW-10 ----
class _SimulateBody(BaseModel):
    region: str
    allergens: list[str] = []


def test_validation_errors_are_logged_without_the_body(caplog):
    from recipe_wrangler.api.routers import generic

    app = FastAPI()
    generic.install_error_handler(app)

    @app.post("/simulate")
    def simulate(payload: _SimulateBody):
        return {}

    with caplog.at_level(logging.WARNING), TestClient(app) as client:
        response = client.post("/simulate", json={"allergens": ["audit-marker-peanut"], "diet": "vegan"})
    assert response.status_code == 422
    assert "audit-marker-peanut" not in caplog.text
    assert "vegan" not in caplog.text
    assert "region" in caplog.text


def test_the_access_log_keeps_parameters_but_not_allergen_or_diet_values():
    from recipe_wrangler.api.logsys import RedactAccessLogFilter

    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("10.0.0.1:1", "GET", "/api/v1/recipes/r/adaptations?mode=nutrition&region=IE"
                                "&allergens=zz-audit&diet=vegan", "1.1", 200), None)
    RedactAccessLogFilter().filter(record)
    line = record.getMessage()
    assert "zz-audit" not in line and "vegan" not in line
    assert "allergens=[redacted]" in line and "region=IE" in line


def test_the_search_log_line_does_not_carry_profile_allergens():
    from recipe_wrangler.api.routers import recipes as R

    logged = R._loggable_constraints({"exclude_allergens": ["peanut"], "diet_tags": ["vegan"],
                                      "cuisines": ["italian"], "limit": 10})
    assert logged == {"exclude_allergens": "[1 redacted]", "diet_tags": "[1 redacted]", "cuisines": ["italian"]}


# -------------------------------------------------------------- RW-12 ----
def test_a_500_keeps_its_request_id(caplog):
    from recipe_wrangler.api import obs_context
    from recipe_wrangler.api.routers import generic

    app = FastAPI()
    generic.install_error_handler(app)
    app.add_middleware(obs_context.RequestContextMiddleware)

    @app.get("/boom")
    def boom():
        raise OverflowError("cannot convert float infinity to integer")

    seen = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen.append(obs_context.get_request_id())

    handler = Capture()
    logging.getLogger("recipe_wrangler.api.routers.generic").addHandler(handler)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/boom", headers={"X-Request-Id": "req-abc"})
    finally:
        logging.getLogger("recipe_wrangler.api.routers.generic").removeHandler(handler)
    assert response.status_code == 500
    assert response.headers["X-Request-Id"] == "req-abc"
    assert "infinity" not in response.text  # generic body
    assert "req-abc" in seen


def test_cors_does_not_reflect_any_origin_with_credentials():
    from recipe_wrangler.api import main

    cors = [m for m in main.app.user_middleware if m.cls.__name__ == "CORSMiddleware"]
    assert cors
    kwargs = cors[0].kwargs
    assert not ("*" in kwargs["allow_origins"] and kwargs["allow_credentials"])
