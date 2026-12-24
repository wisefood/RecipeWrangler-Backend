"""Health check router."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(tags=["ops"])


@router.get("/health")
async def healthcheck() -> dict[str, str]:
    """Liveness: the process answers. No I/O, so it answers while heavy requests run."""
    return {"status": "ok"}


@router.get("/ready")
async def readiness() -> JSONResponse:
    """Readiness: 200 once the startup warmups (search app, swap pools, the
    /simulate swap foods, the embedding model, the service tables) have each
    finished once; 503 with Retry-After before that. The body lists each one,
    so a pod that is ready but degraded says what failed."""
    from recipe_wrangler.api import readiness as R

    ready, warmups = R.status()
    body = {"status": "ready" if ready else "starting", "warmups": warmups}
    if ready:
        return JSONResponse(body)
    return JSONResponse(body, status_code=503, headers={"Retry-After": "10"})


@router.get('/health/matching')
def matching_health() -> dict:
    from sqlalchemy import text
    from recipe_wrangler.utils.nutrition_postgres import get_engine
    from recipe_wrangler.utils.consumer_suitability import composition_policy_versions
    from recipe_wrangler.matching.projection_worker import PROJECTION_PIPELINE_VERSION, background_enabled
    import os
    with get_engine().connect() as c:
        c.execute(text('SET TRANSACTION READ ONLY'))
        c.execute(text("SET LOCAL statement_timeout='60s'"))
        selected=dict(c.execute(text('SELECT release_id,mode FROM matching_deployment WHERE singleton')).mappings().one())
        pending=c.execute(text('SELECT count(*) FROM matching_projection_jobs WHERE generation>completed_generation')).scalar()
    return {**selected,'runtime_mode':os.getenv('NUTRITION_MATCHER_MODE','legacy'),
            'pending_projections':pending,'composition_policy_versions':composition_policy_versions(),
            'projection_pipeline_version':PROJECTION_PIPELINE_VERSION,
            'background_projection_enabled':background_enabled()}
