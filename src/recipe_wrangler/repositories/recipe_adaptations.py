"""Read stored adaptations (table recipe_adaptations: one row per recipe, mode and region)."""

from sqlalchemy import text

from recipe_wrangler.utils.nutrition_postgres import get_engine

_SQL = text(
    "SELECT recipe_id, mode, region, version, status, is_adapted, reason_code, original, adapted, swap, benefit, provenance "
    "FROM recipe_adaptations WHERE recipe_id = :recipe_id AND mode = :mode AND region = :region"
)

# Home region first: stored rows live in the recipe's own region (IE/HU/SI), never EU, so a non-EU row is the home one.
_SQL_ANY_REGION = text(
    "SELECT recipe_id, mode, region, version, status, is_adapted, reason_code, original, adapted, swap, benefit, provenance "
    "FROM recipe_adaptations WHERE recipe_id = :recipe_id AND mode = :mode "
    "ORDER BY (region = 'EU') ASC, region ASC LIMIT 1"
)


def get_adaptation(recipe_id: str, mode: str, region: str) -> dict | None:
    with get_engine().connect() as conn:
        row = conn.execute(_SQL, {"recipe_id": recipe_id, "mode": mode, "region": region}).mappings().first()
    return dict(row) if row else None


def get_any_adaptation(recipe_id: str, mode: str) -> dict | None:
    """The stored row in the recipe's home region — the fallback when the requested region has no row of its own."""
    with get_engine().connect() as conn:
        row = conn.execute(_SQL_ANY_REGION, {"recipe_id": recipe_id, "mode": mode}).mappings().first()
    return dict(row) if row else None
