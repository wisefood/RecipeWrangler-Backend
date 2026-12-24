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
from .config import get_settings


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""

    app = FastAPI(title="RecipeWrangler API", version="0.2.0")
    settings = get_settings()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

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


@app.on_event("startup")
async def startup_event():
    """Application startup hook."""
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

    def _warm_search_app() -> None:
        """Build the NL search app off the request path so the first user
        never pays its init (Groq client + prompt chains)."""
        import logging
        import time as _time
        try:
            from recipe_wrangler.api.dependencies import get_recipe_constraint_extractor
            started = _time.perf_counter()
            get_recipe_constraint_extractor()
            logging.getLogger(__name__).info(
                "search app warmed in %.2fs", _time.perf_counter() - started
            )
        except Exception:
            logging.getLogger(__name__).warning("search app warmup failed", exc_info=True)

    def _warm_pools() -> None:
        """Build the swap pools before the first user asks for a sustainability swap (about 3 s per region)."""
        import logging
        try:
            from recipe_wrangler.services.adaptation.sustainability_live import warm
            warm()
        except Exception:
            logging.getLogger(__name__).warning("sustainability pool warmup failed", exc_info=True)

    def _warm_simulate() -> None:
        """Load the /simulate swap foods (about 9 s) before the first user opens it."""
        import logging
        try:
            from recipe_wrangler.services.adaptation.simulate import warm
            warm()
        except Exception:
            logging.getLogger(__name__).warning("simulate warmup failed", exc_info=True)

    import threading
    threading.Thread(target=_warm_search_app, name="search-app-warmup", daemon=True).start()
    threading.Thread(target=_warm_pools, name="pool-warmup", daemon=True).start()
    threading.Thread(target=_warm_simulate, name="simulate-warmup", daemon=True).start()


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
