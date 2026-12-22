"""Allow stored rows for Healthier + Cheaper and Greener + Cheaper."""
from alembic import op

revision = '20261222_0019'
down_revision = '20261210_0018'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE recipe_adaptations DROP CONSTRAINT IF EXISTS recipe_adaptations_mode_check')
    op.execute("ALTER TABLE recipe_adaptations ADD CONSTRAINT recipe_adaptations_mode_check CHECK (mode IN "
               "('nutrition', 'sustainability', 'cost', 'combined', 'nutrition_cost', 'sustainability_cost'))")


def downgrade():
    op.execute("DELETE FROM recipe_adaptations WHERE mode IN ('nutrition_cost', 'sustainability_cost')")
    op.execute('ALTER TABLE recipe_adaptations DROP CONSTRAINT IF EXISTS recipe_adaptations_mode_check')
    op.execute("ALTER TABLE recipe_adaptations ADD CONSTRAINT recipe_adaptations_mode_check CHECK (mode IN ('nutrition', 'sustainability', 'cost', 'combined'))")
