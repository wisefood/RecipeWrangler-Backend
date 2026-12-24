import os

# Weight tests must be deterministic: never let the live LLM fallback answer (an OpenRouter key is configured).
os.environ.setdefault("LIVE_WEIGHT_LLM_ENABLED", "false")
os.environ.setdefault("RECIPE1M_LLM_FALLBACK_ENABLED", "false")
# Tests must not depend on the developer .env (src modules call load_dotenv, which never overrides set values).
os.environ.setdefault("NUTRITION_MATCHER_MODE", "legacy")
os.environ.setdefault("NUTRITION_TOTALS_MODE", "legacy")
# The in-service model-call caps are process-wide sliding windows; a fast suite
# would hit them across unrelated tests. Off here; the budget tests set them.
for _cap in ("RW_MODEL_CALLS_PER_MINUTE", "RW_MODEL_CALLS_PER_MINUTE_PER_CALLER",
             "RW_MODEL_CALLS_PER_MINUTE_ANONYMOUS", "RW_MODEL_CALLS_PER_DAY"):
    os.environ.setdefault(_cap, "0")
"""Test-process defaults for modules that construct database clients on import."""

import os


os.environ.setdefault("NEO4J_URI", "bolt://localhost:7687")
os.environ.setdefault("NEO4J_USERNAME", "neo4j")
os.environ.setdefault("NEO4J_PASSWORD", "test-only")


# Async tests run without the pytest-asyncio plugin, which is not a project dependency.
import asyncio
import inspect


def pytest_pyfunc_call(pyfuncitem):
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        args = {name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames}
        asyncio.run(pyfuncitem.obj(**args))
        return True
    return None
