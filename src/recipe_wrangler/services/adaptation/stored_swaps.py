"""Swaps for a user with allergens or a diet, from candidates stored beforehand (scripts/adaptation/precompute_candidates.py).

Offline, `build` keeps every swap that passes the engines' own checks for one recipe and region. Live, `pick` drops those that break the
user's allergens, diet, cost or time, and an LLM judges the rest best first. The first it approves is returned with its steps corrected;
when it approves none, the row says so and the caller lists similar recipes. No model is called offline.

Off unless ADAPT_SWAP_REVIEW=1. No spend cap here: each swap is paid for once, and the limit is set on the OpenRouter key."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re

from recipe_wrangler.repositories import recipe_adaptations as repo
from recipe_wrangler.utils.model_registry import from_env

from . import combined_live as cl
from . import nutrition_adaptation as na
from . import sustainability_adaptation as sa
from . import sustainability_live as sl
from .combined import substitute

logger = logging.getLogger(__name__)

MAX_REVIEWS = 3  # swaps the LLM judges for one request before similar recipes answer
# OpenRouter id; through the model registry like every other model id, so a retired id is remapped instead of failing
MODEL = from_env('ADAPT_SWAP_REVIEW_MODEL', default='meta-llama/llama-3.3-70b-instruct')
TIMEOUT_S = 30  # a user is waiting
PRECOOKED = re.compile(r'\b(tinned|canned|cooked)\b', re.I)  # the model's timing notes are wrong for these (owner, 10 Dec)

WHY = {
    'alternatives_add_allergen': 'Every possible swap for this recipe breaks your allergens or diet.',
    'not_cheaper': 'No swap that suits you makes the recipe cheaper.',
    'changes_cost_category': 'Every swap that suits you would make the recipe more expensive.',
    'takes_longer': 'Every swap that suits you would make the recipe take longer to cook.',
    'swap_not_convincing': 'No swap that suits you works well in this dish.',
    'swap_not_checked': 'A swap could not be checked right now.',
}


def enabled() -> bool:
    return os.getenv('ADAPT_SWAP_REVIEW') == '1'


def _load(recipe_id, source):
    """(active profile, snapshot, recipe), checked against each other as the live engines do."""
    from recipe_wrangler.repositories import matching_store as store
    from recipe_wrangler.tools import fetch_recipe_info as fetch

    from .comparison_store import ComparisonLoadError, load_active_snapshot
    from .enhancement_pipeline import _verify_source_binding
    before = store.active_profile(recipe_id, source, include_provenance=True)
    if not before:
        raise ComparisonLoadError('no_active_profile')
    snapshot = load_active_snapshot(recipe_id, source, allow_input_estimates=True)
    if snapshot.run_id != before['run_id']:
        raise ComparisonLoadError('snapshot_run_differs')
    recipe = fetch.fetch_recipe_info_by_id(recipe_id)
    _verify_source_binding(snapshot, recipe, before['profile'])
    return before, snapshot, recipe


def _parts(candidate):
    return candidate['changes'] if candidate['operation'] == 'COMBINED' else [candidate]


def build(recipe_id: str, region: str) -> dict:
    """Every swap candidate of one recipe in one region, before any user filter. Read-only, no model calls."""
    from .service import _region_to_source
    source = _region_to_source(region)
    before, snapshot, recipe = _load(recipe_id, source)
    profile = before['profile']
    case = {'recipe_id': recipe_id, 'region': source, 'title': recipe.get('title') or recipe_id}
    records = na.release_records(snapshot.release_id)
    key = (snapshot.release_id, source)
    if key not in sl._POOLS:
        sl._POOLS[key] = sa._pool(records, source, sl.label_factor_for)
    screen = na.screen_production_swaps(snapshot, profile)
    screen['live_run_id'] = before['run_id']
    nutrition = na.adapt_snapshot(case, screen, snapshot, profile, recipe, records)['qualifying']
    green = sa.adapt(case, snapshot, recipe, records, lambda n, w, lab, cid: sl.item_factor_for(n, w, source, lab, cid),
                     sl.label_factor_for, pool=sl._POOLS[key], keep_all=True)
    wanted = {p.get('candidate_id') for c in nutrition for p in _parts(c)}
    return {'run_id': str(before['run_id']), 'nutrition': nutrition,
            'values': {r['candidate_id']: r['v'] for r in records if r['candidate_id'] in wanted},
            'green': {k: green.get(k) for k in ('status', 'reason', 'why_no_suggestion', 'co2_total', 'co2_per_serving', 'serves', 'title', 'candidates')}}


def pick(recipe_id, mode, region, allergens=(), diet=None, cost='any', time='any'):
    """The answer for this user from the stored candidates, or None when there are none for the recipe as it is now."""
    region = str(region).upper()
    data = repo.get_candidates(recipe_id, region)
    if data is None:
        return None
    from .comparison_store import ComparisonLoadError
    from .service import _region_to_source
    try:
        before, snapshot, recipe = _load(recipe_id, _region_to_source(region))
    except ComparisonLoadError:
        return None
    if str(before['run_id']) != data['run_id']:  # the recipe was profiled again since the candidates were stored
        return None
    applied = {'allergens': list(allergens), 'diet': diet}
    lines = [i.original_text or i.name or '' for i in snapshot.ingredients]
    own = na.user_restriction_problems(lines, allergens, diet)
    if own:
        return _empty(recipe_id, mode, region, 'not_suitable_for_user', 'recipe_breaks_user_restriction',
                      cl.WHY['recipe_breaks_user_restriction'], applied, offending=own)
    dropped = set()
    fits = _user_filter(recipe_id, region, cost, time, dropped)
    texts = lines + [d.get('matched_nutritional_ingredient') or '' for d in before['profile']['details']]
    nutrition = [c for c in data['nutrition']
                 if fits(_parts(c), na.restriction_problems(_parts(c), texts, allergens, diet))]
    green = []
    for c in data['green'].get('candidates') or []:
        bad = na.restriction_problems([{'operation': 'SWAP_FOOD', 'candidate_label': c['to_label'], 'matched_label': c['from_label']}],
                                      lines, allergens, diet)
        if fits([dict(cl._change(c), half_lentils=c.get('partial'))], bad):
            green.append(c)
    green = sa.distinct(green)[:8]
    options = _options(mode, region, data, before, snapshot, recipe, nutrition, green, applied, fits.price_ok)
    reviews = 0
    for row in options:
        verdict = judge(row)
        if verdict is None:
            return _empty(recipe_id, mode, region, 'no_suggestion', 'swap_not_checked', WHY['swap_not_checked'], applied)
        if verdict['swap_ok']:
            return _reviewed(row, verdict)
        reviews += 1
        if reviews == MAX_REVIEWS:
            break
    if reviews:
        code = 'swap_not_convincing'
    elif dropped:  # there were swaps, the user's options removed them all
        code = next(c for c in ('alternatives_add_allergen', 'takes_longer', 'changes_cost_category', 'not_cheaper') if c in dropped)
    else:
        if mode == 'sustainability' and data['green'].get('status') == 'not_scored':
            return _empty(recipe_id, mode, region, 'not_scored', data['green']['reason'], None, applied)
        code = {'nutrition': 'no_healthier_option', 'combined': 'no_option_for_both',
                'sustainability': data['green'].get('why_no_suggestion') or 'no_lower_impact_option'}[mode]
    from .adaptation_row import MODES
    return _empty(recipe_id, mode, region, 'no_suggestion', code, WHY.get(code) or MODES[mode][2].get(code), applied)


def _user_filter(recipe_id, region, cost, time, dropped):
    """`fits(changes, restriction problems)`; records in `dropped` why anything was refused."""
    from . import fallback, time_swap
    price_ok = fallback.price_filter(recipe_id, region, cost) if cost != 'any' else None

    def fits(changes, bad):
        if bad:
            dropped.add('alternatives_add_allergen')
        elif time == 'same' and time_swap.takes_longer(changes):
            dropped.add('takes_longer')
        elif price_ok is not None and not price_ok(changes):
            dropped.add('not_cheaper' if cost == 'cheaper' else 'changes_cost_category')
        else:
            return True
        return False

    fits.price_ok = price_ok
    return fits


def _options(mode, region, data, before, snapshot, recipe, nutrition, green, applied, price_ok):
    """Adapted rows, best first."""
    recipe_id = snapshot.recipe_id
    title = recipe.get('title') or recipe_id
    if mode == 'nutrition':
        for c in sorted(nutrition, key=na.rank, reverse=True):
            result = {'recipe_id': recipe_id, 'title': title, 'outcome': 'adapted', 'adaptation': na.adaptation_of(c),
                      'applied_restrictions': applied}
            result['card'] = {'ingredients': na.ingredient_lines(result, snapshot), 'instructions': recipe.get('instructions'),
                              'notes': list(dict.fromkeys(na.STEP_NOTES[x['category']] for x in result['adaptation']['changes']
                                                          if x.get('category') in na.STEP_NOTES))}
            yield na.live_row(result, region)
    elif mode == 'sustainability':
        case = {'recipe_id': recipe_id, 'title': title}
        for c in green:
            yield sl.candidate_row(case, region, snapshot, recipe, data['green'], c, applied)
    else:
        yield from _combined_options(region, data, before, snapshot, recipe, nutrition, green, applied, price_ok)


def _combined_options(region, data, before, snapshot, recipe, nutrition, green, applied, price_ok):
    from .nutrition_adaptation_llm import STEP_NUMBER, flat_steps
    from .service import _region_to_source
    evaluator, _ = na.make_evaluator(snapshot, before['profile'])
    co2_total = data['green'].get('co2_total')
    if evaluator is None or co2_total is None:
        return
    source = _region_to_source(region)
    texts, factors = {}, {}
    for i in snapshot.ingredients:
        texts[i.position] = i.original_text or i.name or ''
        weight = i.quantity.weight_g or 0
        label = (i.composition.provenance.get('candidate') or {}).get('document', '') if i.composition else ''
        candidate_id = (i.composition.provenance.get('candidate_id') or '') if i.composition else ''
        factors[i.position] = (weight, sl.item_factor_for(i.name or i.original_text or '', weight, source, label, candidate_id)[0])
    values = dict(data['values'], **{c.get('candidate_id'): c.get('to_values') for c in green})
    pack = na.candidate_pack(nutrition)
    rejected = []

    def allowed(changes):  # two changes that each fit the price may not fit it together; a rejected set is not offered twice
        shaped = [cl._change(c) for c in changes]
        return _signature(shaped) not in rejected and (price_ok is None or price_ok(shaped))

    steps = [STEP_NUMBER.sub('', s) for s in flat_steps(recipe.get('instructions'))]
    for one_goal in (False, True):
        while best := substitute(pack, green, evaluator['evaluate'], factors, values, sl.label_factor_for, co2_total,
                                 snapshot.serves or 1, one_goal=one_goal, price_ok=allowed):
            row = cl.build_row(snapshot.recipe_id, region, recipe.get('title') or snapshot.recipe_id, texts, steps, best, one_goal)
            rejected.append(_signature(row['swap']))
            yield dict(row, applied_restrictions=applied)


def _signature(changes):
    return sorted((str(c.get('position')), str(c.get('candidate_label'))) for c in changes)


class _Hosted:
    """The client `review` calls: hosted OpenRouter only, never a local model."""
    case = None

    def __call__(self, messages, schema_name, max_tokens):
        if os.getenv('ADAPT_LLM_SOURCE', '').strip().lower() != 'openrouter':
            raise RuntimeError('ADAPT_LLM_SOURCE must be openrouter: local models are not allowed')
        import openai

        from .llm_judge import _llm_config
        config = _llm_config()
        with openai.OpenAI(base_url=config['base_url'], api_key=config['api_key'], timeout=TIMEOUT_S, max_retries=0) as client:
            response = client.chat.completions.create(model=MODEL, temperature=0.0, max_tokens=max_tokens, messages=messages,
                                                      response_format={'type': 'json_object'}, extra_body={'reasoning': {'enabled': False}, 'provider': {'ignore': ['cloudflare']}})  # it answers JSON mode with broken JSON (7 of 7, 22 Dec)
        usage = response.usage
        logger.info('swap review %s: %s prompt, %s completion tokens', self.case,
                    getattr(usage, 'prompt_tokens', None), getattr(usage, 'completion_tokens', None))
        if response.choices[0].finish_reason != 'stop':
            raise ValueError('incomplete_response')
        return response.choices[0].message.content or ''


def judge(row) -> dict | None:
    """The LLM's verdict on one swap, stored so each swap is paid for once (it does not depend on the user). None when it cannot be asked."""
    key = hashlib.sha256(json.dumps([row['recipe_id'], row['original']['lines'], row['original']['steps'], row['adapted']['lines']],
                                    sort_keys=True).encode()).hexdigest()
    try:
        stored = repo.get_review(key)
        if stored is not None:
            return stored
        from .step_review import JUDGE_SYSTEM, JudgeOut, review
        out = review(_Hosted(), row, key, JUDGE_SYSTEM, JudgeOut)
        if out is None:  # the model's answer failed the checks twice
            return None
        verdict = {'swap_ok': out.swap_ok, 'steps': None if out.steps_fit else out.steps, 'notes': [n for n in out.notes if n.strip()],
                   'problems': out.problems, 'model': MODEL}
        repo.set_review(key, verdict)
        return verdict
    except Exception:  # without a verdict no swap is shown; the user still gets similar recipes
        logger.exception('swap review failed for %s', row.get('recipe_id'))
        return None


def _reviewed(row, verdict):
    adapted = dict(row['adapted'], steps=verdict['steps']) if verdict.get('steps') else row['adapted']
    changes = row['swap'] if isinstance(row['swap'], list) else [row['swap']]
    notes = [] if any(PRECOOKED.search(c.get('candidate_label') or '') for c in changes) else verdict.get('notes') or []
    benefit = dict(row['benefit'], notes=list(row['benefit'].get('notes') or []) + [{'kind': 'method', 'text': t} for t in notes])
    return dict(row, adapted=adapted, benefit=benefit,
                provenance=dict(row.get('provenance') or {}, steps_review={'model': verdict.get('model')}))


def _empty(recipe_id, mode, region, status, code, reason, applied, **extra):
    return dict(recipe_id=recipe_id, mode=mode, region=region, version='live', source='stored_candidates', status=status, is_adapted=False,
                reason_code=code, reason=reason, original=None, adapted=None, swap=None, benefit=None,
                provenance={'source': 'stored_candidates'}, applied_restrictions=applied, **extra)
