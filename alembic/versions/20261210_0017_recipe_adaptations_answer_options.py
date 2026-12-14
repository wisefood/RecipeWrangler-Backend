"""Store the finished answer for every cost and time option beside the default answer."""
from alembic import op

revision = '20261210_0017'
down_revision = '20261209_0016'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE recipe_adaptations ADD COLUMN IF NOT EXISTS answer_options jsonb')


def downgrade():
    op.execute('ALTER TABLE recipe_adaptations DROP COLUMN IF EXISTS answer_options')
