"""Make `swap` of stored nutrition adaptations name the change their text shows.

The first load stored the code's first candidate in `swap`, while title, lines and steps show the candidate the model chose.
Only rows of the first load whose adapted title still matches are updated, so running it again changes nothing: a row that
regenerate_nutrition.py rewrote (version 2026-12-09 or later) keeps its own swap. Without that guard the 14 Dec bundle restore, whose
alembic_version was below this revision, put these old swaps back under the regenerated text."""
import json
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = '20261208_0013'
down_revision = '20261120_0012'
branch_labels = None
depends_on = None

DATA = Path(__file__).resolve().parents[1] / 'data' / '20261208_0013_swaps.json'


def upgrade():
    sql = text("""UPDATE public.recipe_adaptations SET swap = CAST(:swap AS jsonb),
        provenance = provenance || jsonb_build_object('grade_after', CAST(:grade_after AS text)), updated_at = now()
        WHERE recipe_id = :recipe_id AND region = :region AND mode = 'nutrition' AND adapted->>'title' = :title
        AND version < '2026-12-09' AND swap IS DISTINCT FROM CAST(:swap AS jsonb)""")
    for row in json.loads(DATA.read_text()):
        op.get_bind().execute(sql, dict(row, swap=json.dumps(row['swap'], ensure_ascii=False)))


def downgrade():
    pass  # the earlier values were wrong; there is nothing to restore
