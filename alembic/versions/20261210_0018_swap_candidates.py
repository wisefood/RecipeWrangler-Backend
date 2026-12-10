"""All swap candidates per recipe and region, and the LLM's verdict per swap."""
from alembic import op

revision = '20261210_0018'
down_revision = '20261210_0017'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('CREATE TABLE IF NOT EXISTS recipe_swap_candidates (recipe_id text NOT NULL, region text NOT NULL, run_id text NOT NULL, '
               'data jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (recipe_id, region))')
    op.execute('CREATE TABLE IF NOT EXISTS adaptation_swap_reviews (key text PRIMARY KEY, verdict jsonb NOT NULL, '
               'created_at timestamptz NOT NULL DEFAULT now())')


def downgrade():
    op.execute('DROP TABLE IF EXISTS adaptation_swap_reviews')
    op.execute('DROP TABLE IF EXISTS recipe_swap_candidates')
