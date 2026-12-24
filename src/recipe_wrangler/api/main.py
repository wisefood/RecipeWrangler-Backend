"""FastAPI application exposing RecipeWrangler services."""

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from recipe_wrangler.api.routers.generic import install_error_handler
import recipe_wrangler.api.logsys as logsys
import uvicorn
from recipe_wrangler.utils.env_loader import load_runtime_env

# Load env once before importing modules that resolve settings at import time.
load_runtime_env()

from . import obs_context, wf_telemetry
from .body_limit import BodySizeLimitMiddleware
from .config import get_settings


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""

    # RW_DISABLE_DOCS=1 hides /docs, /redoc and /openapi.json (the full write
    # surface) where nobody needs them; FoodChat reads /api/v2/tools instead.
    docs_off = os.getenv("RW_DISABLE_DOCS", "").strip().lower() in {"1", "true", "yes", "on"}
    app = FastAPI(
        title="RecipeWrangler API",
        version="0.2.0",
        **({"docs_url": None, "redoc_url": None, "openapi_url": None} if docs_off else {}),
    )
    settings = get_settings()

    origins = settings.cors_allow_origins or ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        # A wildcard origin with credentials makes Starlette reflect any Origin
        # (RW-12). No browser calls this service; credentials only with an
        # explicit origin list.
        allow_credentials="*" not in origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Oversized bodies are refused before they are read whole (RW-5).
    app.add_middleware(BodySizeLimitMiddleware)

    # Adopt the gateway's X-Request-Id (or mint one for a direct caller). Added
    # last, so it sits outermost and the id exists before anything else logs —
    # including the one INFO line `recipe_search` already emits per search.
    app.add_middleware(obs_context.RequestContextMiddleware)
    return app


from .routers import catalog, health, ingest, recipes, tools

# Get settings
settings = get_settings()
logsys.configure()
# Every log line carries the correlation id of the request that caused it.
obs_context.install_log_filter()
# Report searches and model spend back to the gateway, which owns the
# analytics store. No-op unless ANALYTICS_ENABLED and an ingest secret
# are both set.
wf_telemetry.TELEMETRY.start(app="recipewrangler")

app = create_app()
install_error_handler(app)

# Serve locally generated images (e.g. Irish_SafeFood FLUX images)
_data_dir = Path(os.getenv('NUTRITION_MATCHING_ASSET_ROOT', str(Path(__file__).resolve().parents[3]))) / "data"
if _data_dir.exists():
    app.mount("/static/data", StaticFiles(directory=str(_data_dir)), name="static_data")

# Register routers
app.include_router(health.router)
app.include_router(recipes.router, prefix="/api/v1")

# Catalog-backed reads on /api/v2, served from the `recipes` alias. Mounted
# alongside v1 rather than replacing it, so consumers can move over one at a
# time instead of requiring a single cut-over.
app.include_router(catalog.router)

# Agent-facing tool surface: a narrow, self-describing set of named
# capabilities for FoodChat and other LLM callers, rather than a query
# language they would have to learn.
app.include_router(tools.router)
app.include_router(ingest.router)

# Adaptation endpoints (adapt/suggestions, adapt/simulate). The router carries
# its own /api/v1/recipes prefix; it also remains runnable standalone via
# recipe_wrangler.services.adaptation.app for isolated development.
from recipe_wrangler.services.adaptation.router import router as adaptation_router  # noqa: E402

app.include_router(adaptation_router)


def _warn_if_hub_online() -> None:
    """The embedding model must come from the image, not huggingface.co at request time (RW-6)."""
    import logging

    if os.getenv("HF_HUB_OFFLINE", "").strip().lower() not in {"1", "true", "yes", "on"}:
        logging.getLogger(__name__).warning(
            "HF_HUB_OFFLINE is not set: loading the embedding model may contact huggingface.co. "
            "Bake the model into the image and set HF_HUB_OFFLINE=1 (the compose file does)."
        )


@app.on_event("startup")
async def startup_event():
    """Application startup hook."""
    from recipe_wrangler.api import identity, readiness

    identity.log_identity_mode()
    _warn_if_hub_online()
    if os.getenv('NUTRITION_MATCHER_MODE', 'legacy').lower() == 'new':
        from recipe_wrangler.repositories.matching_store import deployment
        from recipe_wrangler.matching.runtime import engine
        from recipe_wrangler.matching import projection_worker
        selected = deployment()
        release = os.getenv('NUTRITION_MATCHING_RELEASE') or selected['release_id']
        if selected != {'release_id': release, 'mode': 'new'}:
            raise RuntimeError('Matching runtime and production deployment disagree')
        engine(release).embed('startup readiness')
        projection_worker.start()

    # Each warmup runs in its own thread, is retried with backoff when it
    # fails, and reports to /ready, which answers 200 once every gating one
    # has finished once (RW-6). A failure is logged by the registry.

    def _warm_search_app() -> None:
        """Build the NL search app off the request path so the first user
        never pays its init (Groq client + prompt chains)."""
        from recipe_wrangler.api.dependencies import get_recipe_constraint_extractor
        get_recipe_constraint_extractor()

    def _warm_pools() -> None:
        """Build the swap pools before the first user asks for a sustainability swap (about 3 s per region)."""
        from recipe_wrangler.services.adaptation.sustainability_live import warm
        warm()

    def _warm_simulate_targets() -> None:
        """Load the release records and /simulate swap foods (about 9 s) before the first user opens it."""
        from recipe_wrangler.repositories.matching_store import deployment
        from recipe_wrangler.services.adaptation import simulate
        from recipe_wrangler.services.adaptation.service import _region_to_source
        release_id = deployment()['release_id']
        for region in ('IE', 'HU', 'SI', 'EU'):
            simulate.targets(release_id, _region_to_source(region))

    def _warm_simulate_usage() -> None:
        """The recipe-usage count for /simulate/foods ordering: minutes on a cold cache, so it does not
        gate readiness; /simulate/foods answers 503 + Retry-After until it lands."""
        from recipe_wrangler.repositories.matching_store import deployment
        from recipe_wrangler.services.adaptation import simulate
        simulate.load_usage(deployment()['release_id'])

    def _warm_embeddings() -> None:
        """Load the embedding model now, not on the first /profile (and not from the Hub mid-request)."""
        from recipe_wrangler.utils.get_embeddings import get_embeddings
        get_embeddings("warmup")

    def _ensure_schema() -> None:
        """The service's own tables, once, here rather than from a request (RW-9)."""
        from recipe_wrangler.utils.schema_setup import ensure_schema
        ensure_schema()

    def _warm_simulate() -> None:
        # One after the other, as before: both are heavy reads on the same tables.
        readiness.run("simulate_targets", _warm_simulate_targets)
        readiness.run("simulate_usage", _warm_simulate_usage, gating=False)

    import threading

    readiness.register("simulate_targets")
    readiness.register("simulate_usage", gating=False)
    threading.Thread(target=_warm_simulate, name="warmup-simulate", daemon=True).start()
    readiness.start("schema", _ensure_schema)
    readiness.start("search_app", _warm_search_app)
    readiness.start("swap_pools", _warm_pools)
    readiness.start("embeddings", _warm_embeddings)


@app.on_event("shutdown")
async def shutdown_event():
    """Clean up resources on application shutdown."""
    from recipe_wrangler.matching import projection_worker
    projection_worker.stop()
    from recipe_wrangler.utils.nutrition_postgres import close_engine
    close_engine()

if __name__ == "__main__":
    uvicorn.run(
        "recipe_wrangler.api.main:app",
        host="127.0.0.1",  # localhost only; reach it via ssh -L
        port=settings.api_port or int(os.getenv("PORT", "8001")),
        reload=True,
    )
