"""Cache of graph candidate name -> matched composition reference, per release and region.

Live adaptation matched each candidate name again on every request (~0.2 s each, 70% of request time).
Rows are keyed by release, so a new release starts empty; deleting rows is always safe."""
from alembic import op

revision = '20261209_0014'
down_revision = '20261208_0013'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE IF NOT EXISTS public.matching_candidate_cache (
        release_id text NOT NULL, nutrition_source text NOT NULL, name text NOT NULL, detail jsonb,
        created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (release_id, nutrition_source, name))""")


def downgrade():
    op.execute('DROP TABLE IF EXISTS public.matching_candidate_cache')
