"""Store the finished answer to an unrestricted request on the adaptation row (swap and rewrite, or similar recipes)."""
from alembic import op

revision = '20261209_0015'
down_revision = '20261209_0014'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE recipe_adaptations ADD COLUMN IF NOT EXISTS answer jsonb')


def downgrade():
    op.execute('ALTER TABLE recipe_adaptations DROP COLUMN IF EXISTS answer')
