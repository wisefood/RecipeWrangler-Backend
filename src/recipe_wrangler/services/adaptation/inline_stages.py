"""The stages our stored adaptations went through offline, run for one recipe we do not store: the engine, the model's choice and
rewrite (nutrition, sustainability) and the model's check of the cooking steps. Hosted model only; on any model failure the code-written
answer is kept. Nothing is written to a database."""
from __future__ import annotations

import logging

from recipe_wrangler.repositories import matching_store as store
from recipe_wrangler.tools import fetch_recipe_info as fetch

from . import combined_live, stored_swaps
from . import nutrition_adaptation as na
from . import nutrition_adaptation_llm as L
from . import sustainability_adaptation as sa
from . import sustainability_live as sl
from . import sustainability_llm as susl
from .comparison_store import load_active_snapshot
from .service import _region_to_source
from .wording import readable

logger = logging.getLogger(__name__)


def _lines(snapshot):
    items = sorted(snapshot.ingredients, key=lambda i: i.position)
    return [{'position': i.position, 'text': i.original_text or i.name or '', 'weight_g': i.quantity.weight_g} for i in items]


def _rewrite(result, recipe, lines, client, stages=None):
    try:
        return L.run_llm_stages(result, recipe, lines, client, stages)
    except Exception:  # an unreachable model leaves the code-written answer
        logger.exception('rewrite failed for %s', result.get('recipe_id'))
        return {'status': 'unavailable'}


def _nutrition(recipe_id, region, client):
    """As `scripts/adaptation/regenerate_nutrition.build_row`."""
    source = _region_to_source(region)
    result = na.adapt_active_recipe(recipe_id, source)
    row = na.live_row(result, region)
    if result['outcome'] == 'enriched':
        row['swap'][0]['category'] = 'add_' + result['enrichment']['gates']['gap']
    if result['outcome'] == 'adapted':
        lines = _lines(load_active_snapshot(recipe_id, source, allow_input_estimates=True))
        llm = _rewrite(result, fetch.fetch_recipe_info_by_id(recipe_id), lines, client)
        if llm['status'] == 'ok':
            new = {x['position']: x['new'] for x in llm['ingredient_lines']}
            candidate = llm['candidate']
            row.update(swap=candidate['changes'], benefit=llm['benefit'],
                       adapted={'title': llm['title'], 'lines': [new.get(x['position'], x['text']) for x in lines], 'steps': llm['instructions'],
                                    'changed_positions': sorted(new)},
                       provenance=dict(row['provenance'], text='llm_rewrite', grade_before=candidate['grade_before'], grade_after=candidate['grade_after']))
        else:
            row['provenance'] = dict(row['provenance'], llm_status=llm['status'])
    return row


def _sustainability(recipe_id, region, client):
    source = _region_to_source(region)
    snapshot = load_active_snapshot(recipe_id, source, allow_input_estimates=True)
    recipe = fetch.fetch_recipe_info_by_id(recipe_id)
    case = {'recipe_id': recipe_id, 'region': source, 'title': recipe.get('title') or recipe_id}
    records = na.release_records(snapshot.release_id)
    key = (snapshot.release_id, source)
    if key not in sl._POOLS:
        sl._POOLS[key] = sa._pool(records, source, sl.label_factor_for)
    out = sa.adapt(case, snapshot, recipe, records, lambda n, w, lab, cid: sl.item_factor_for(n, w, source, lab, cid), sl.label_factor_for,
                   pool=sl._POOLS[key])
    row = sl.adapt_recipe(case, snapshot, recipe, records, region)
    if row['status'] != 'adapted' or out.get('status') != 'adapted':
        return row
    lines = _lines(snapshot)
    llm = _rewrite({'recipe_id': recipe_id, 'title': out['title'], 'outcome': 'adapted', 'candidate_pack': susl.pack(out)},
                   recipe, lines, client, susl.STAGES)
    if llm['status'] != 'ok':  # the code-written line, without its instruction arrow
        adapted = row['adapted']
        lines_now = [' '.join(f'Use {new} instead of {old}'.split()) if new else old for old, _, new in (x.partition('  →  use ') for x in adapted['lines'])]
        return dict(row, adapted=dict(adapted, lines=lines_now), provenance=dict(row['provenance'], llm_status=llm['status']))
    new = {x['position']: x['new'] for x in llm['ingredient_lines']}
    row.update(swap=llm['candidate']['changes'][0], benefit=llm['benefit'],
               adapted={'title': llm['title'], 'lines': [new.get(x['position'], x['text']) for x in lines], 'steps': llm['instructions'],
                            'changed_positions': sorted(new)},
               provenance=dict(row['provenance'], text='llm_rewrite', flags=llm['candidate']['flags']))
    return row


def stored_row(recipe_id, mode, region, client):
    """The row the offline batch would have stored for this recipe, mode and region."""
    if mode == 'nutrition':
        row = _nutrition(recipe_id, region, client)
    elif mode == 'sustainability':
        row = _sustainability(recipe_id, region, client)
    elif mode in combined_live.KEEP:
        row = combined_live.adapt_cheaper(recipe_id, region, mode=mode)
    else:
        row = combined_live.adapt_active_recipe(recipe_id, region)
    if row.get('status') == 'failed':
        row = dict(row, status='not_scored', is_adapted=False)
    return readable(with_reviewed_steps(row, client))


def with_reviewed_steps(row, client):
    """The model's check of the cooking steps against the swap, as `scripts/adaptation/review_steps.py`. Additions keep their steps."""
    provenance = {k: v for k, v in (row.get('provenance') or {}).items() if k != 'needs_step_review'}
    if row.get('status') != 'adapted' or not (row.get('original') or {}).get('steps') or 'steps_review' in provenance:
        return row
    changes = row['swap'] if isinstance(row['swap'], list) else [row['swap']]
    if any('addition' in c or str(c.get('category')).startswith('add_') for c in changes):
        return row
    try:
        from .step_review import review
        out = review(client, row, store.digest([row['adapted'], row['swap']]))
    except Exception:
        logger.exception('step review failed for %s', row.get('recipe_id'))
        return row
    if out is None:  # the model's answer failed the checks twice
        return row
    verdict = {'steps': None if out.steps_fit else out.steps, 'notes': [n for n in out.notes if n.strip()], 'model': stored_swaps.MODEL}
    return stored_swaps._reviewed(dict(row, provenance=provenance), verdict)
