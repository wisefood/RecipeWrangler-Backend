"""Read stored adaptations (table recipe_adaptations: one row per recipe, mode and region)."""

from sqlalchemy import text

from recipe_wrangler.repositories.matching_store import inline_for, inline_recipe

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
    inline = inline_for(recipe_id)
    if inline:
        row = inline.get('rows', {}).get((mode, region))
        return dict(row) if row else None
    with get_engine().connect() as conn:
        row = conn.execute(_SQL, {"recipe_id": recipe_id, "mode": mode, "region": region}).mappings().first()
    return dict(row) if row else None


def get_any_adaptation(recipe_id: str, mode: str) -> dict | None:
    """The stored row in the recipe's home region — the fallback when the requested region has no row of its own."""
    if inline_for(recipe_id):
        return None
    with get_engine().connect() as conn:
        row = conn.execute(_SQL_ANY_REGION, {"recipe_id": recipe_id, "mode": mode}).mappings().first()
    return dict(row) if row else None


def get_answer(recipe_id: str, mode: str, region: str) -> dict | None:
    """The precomputed answer to an unrestricted request; None when absent or the column is not migrated yet."""
    try:
        with get_engine().connect() as conn:
            row = conn.execute(text("SELECT answer FROM recipe_adaptations WHERE recipe_id = :r AND mode = :m AND region = :g"),
                               {"r": recipe_id, "m": mode, "g": region}).first()
    except Exception:
        return None
    return row[0] if row else None


def get_option(recipe_id: str, mode: str, region: str, option: str) -> dict | None:
    """The precomputed answer for a cost and time option ('cheaper:any'); None when absent or the column is not migrated yet."""
    try:
        with get_engine().connect() as conn:
            row = conn.execute(text("SELECT answer_options -> :o FROM recipe_adaptations WHERE recipe_id = :r AND mode = :m AND region = :g"),
                               {"o": option, "r": recipe_id, "m": mode, "g": region}).first()
    except Exception:
        return None
    return row[0] if row else None


def set_options(recipe_id: str, mode: str, region: str, options: dict) -> None:
    import json
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE recipe_adaptations SET answer_options = CAST(:a AS jsonb) WHERE recipe_id = :r AND mode = :m AND region = :g"),
                     {"a": json.dumps(options), "r": recipe_id, "m": mode, "g": region})


def set_answer(recipe_id: str, mode: str, region: str, answer: dict) -> None:
    import json
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE recipe_adaptations SET answer = CAST(:a AS jsonb) WHERE recipe_id = :r AND mode = :m AND region = :g"),
                     {"a": json.dumps(answer), "r": recipe_id, "m": mode, "g": region})


def get_candidates(recipe_id: str, region: str) -> dict | None:
    """All stored swap candidates of a recipe in one region; None when absent or the table is not migrated yet."""
    inline = inline_for(recipe_id)
    if inline:
        return inline.get('candidates', {}).get(region)
    try:
        with get_engine().connect() as conn:
            row = conn.execute(text("SELECT data FROM recipe_swap_candidates WHERE recipe_id = :r AND region = :g"),
                               {"r": recipe_id, "g": region}).first()
    except Exception:
        return None
    return row[0] if row else None


def set_candidates(recipe_id: str, region: str, run_id: str, data: dict) -> None:
    import json
    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO recipe_swap_candidates (recipe_id, region, run_id, data) VALUES (:r, :g, :n, CAST(:d AS jsonb)) "
                          "ON CONFLICT (recipe_id, region) DO UPDATE SET run_id = excluded.run_id, data = excluded.data, created_at = now()"),
                     {"r": recipe_id, "g": region, "n": run_id, "d": json.dumps(data, default=str)})


def get_review(key: str) -> dict | None:
    inline = inline_recipe.get()
    if inline:  # verdicts on a recipe we do not store stay in memory
        return inline['reviews'].get(key)
    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT verdict FROM adaptation_swap_reviews WHERE key = :k"), {"k": key}).first()
    return row[0] if row else None


def set_review(key: str, verdict: dict) -> None:
    inline = inline_recipe.get()
    if inline:
        inline['reviews'][key] = verdict
        return
    import json
    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO adaptation_swap_reviews (key, verdict) VALUES (:k, CAST(:v AS jsonb)) ON CONFLICT (key) DO NOTHING"),
                     {"k": key, "v": json.dumps(verdict)})
