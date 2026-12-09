"""Allow stored combined (nutrition and sustainability together) adaptation rows."""
from alembic import op

revision = '20261209_0016'
down_revision = '20261209_0015'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE recipe_adaptations DROP CONSTRAINT IF EXISTS recipe_adaptations_mode_check')
    op.execute("ALTER TABLE recipe_adaptations ADD CONSTRAINT recipe_adaptations_mode_check CHECK (mode IN ('nutrition', 'sustainability', 'cost', 'combined'))")


def downgrade():
    op.execute("DELETE FROM recipe_adaptations WHERE mode = 'combined'")
    op.execute('ALTER TABLE recipe_adaptations DROP CONSTRAINT IF EXISTS recipe_adaptations_mode_check')
    op.execute("ALTER TABLE recipe_adaptations ADD CONSTRAINT recipe_adaptations_mode_check CHECK (mode IN ('nutrition', 'sustainability', 'cost'))")
