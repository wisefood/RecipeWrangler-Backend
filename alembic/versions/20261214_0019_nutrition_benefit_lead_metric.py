"""Make `benefit.metric` of stored nutrition adaptations name what the swap improves most.

The code-written rows took the first nutrient that improved at all, in a fixed order, so a wholemeal pasta swap
reported 0.15 g less sugar instead of 1.5 g more fibre. The metric is recomputed with `lead_improvement` from each
answer's own per-serving values: in the `benefit` column, in `answer` and in every `answer_options` entry.
Rows whose metric is already the lead one are not touched; running it again changes nothing."""
import json

from alembic import op
from sqlalchemy import text

from recipe_wrangler.services.adaptation.nutrition_adaptation import restate_benefit_metric

revision = '20261214_0019'
down_revision = '20261210_0018'
branch_labels = None
depends_on = None


def restate_row(benefit, answer, options):
    """Returns (benefit, answer, options, changed) with every nutrition metric restated."""
    changed = False
    if answer and benefit:
        # The `benefit` column is the default answer's benefit: restate it against that answer's values.
        column = {'benefit': benefit, 'nutrients_per_serving': answer.get('nutrients_per_serving'), 'swap': answer.get('swap')}
        changed |= restate_benefit_metric(column)
    changed |= restate_benefit_metric(answer)
    for option in (options or {}).values():
        changed |= restate_benefit_metric(option)
    return benefit, answer, options, changed


def upgrade():
    bind = op.get_bind()
    rows = bind.execute(text("SELECT recipe_id, region, benefit, answer, answer_options FROM public.recipe_adaptations "
                             "WHERE mode = 'nutrition' AND status = 'adapted'")).mappings().all()
    update = text("UPDATE public.recipe_adaptations SET benefit = CAST(:benefit AS jsonb), answer = CAST(:answer AS jsonb), "
                  "answer_options = CAST(:options AS jsonb), updated_at = now() "
                  "WHERE recipe_id = :recipe_id AND region = :region AND mode = 'nutrition'")
    def as_json(value):  # SQL NULL stays NULL, not a JSON null
        return None if value is None else json.dumps(value, ensure_ascii=False)

    for row in rows:
        benefit, answer, options, changed = restate_row(row['benefit'], row['answer'], row['answer_options'])
        if changed:
            bind.execute(update, dict(recipe_id=row['recipe_id'], region=row['region'], benefit=as_json(benefit),
                                      answer=as_json(answer), options=as_json(options)))


def downgrade():
    pass  # the earlier metrics were wrong; there is nothing to restore
