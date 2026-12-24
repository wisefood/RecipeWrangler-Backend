"""The service's own tables, created or upgraded once at startup, never from a request.

Two tables used to be created from the request path: the profiles table on
the first trace write (CREATE TABLE / ALTER TABLE / CREATE UNIQUE INDEX), and
the source-import runs table on every ingest call (RW-9). Both now run here,
from the startup warmup, so a request never issues DDL.

``RW_STARTUP_DDL=0`` turns this off for a deployment whose migrations own the
schema (Alembic, run as a separate job with a role that may run DDL, while
the service connects with a DML-only role). With it off, a missing table
fails the writes that need it, loudly, instead of being created on the fly.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return os.getenv("RW_STARTUP_DDL", "1").strip().lower() not in {"0", "false", "no", "off"}


def ensure_schema() -> None:
    """Create or upgrade the service-owned tables. Raises on failure (the warmup records it)."""
    if not enabled():
        logger.info("startup DDL disabled (RW_STARTUP_DDL=0); the schema is managed by migrations")
        return
    from recipe_wrangler.ingest import runs
    from recipe_wrangler.utils.nutrition_postgres import ensure_profiles_table

    ensure_profiles_table()
    runs.ensure_table()
    logger.info("service tables are in place")
