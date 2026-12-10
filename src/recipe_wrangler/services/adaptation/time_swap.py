"""The cooking-time option. Almost no ingredient swap changes the time: dried pulses to tinned makes a recipe faster, and a few
healthier swaps make it slower."""
import re

PULSE = re.compile(r'\b(beans?|chick ?peas?|lentils?)\b', re.I)
TINNED = re.compile(r'\b(tins?|tinned|cans?|canned)\b', re.I)
QUICK = re.compile(r'red.*lentil|lentil.*(red|split)|green beans?|string beans?|broad beans?|vanilla|coffee', re.I)
SLOWER_CATEGORIES = {'brown_rice', 'canned_chickpeas_to_cooked', 'canned_beans_to_cooked'}
SLOWER_FOOD = re.compile(r'\bbarley\b|brown.*\brice\b|\brice\b.*brown', re.I)
COOKED_PER_DRY = 2.5  # dried pulses roughly this much heavier once cooked


def takes_longer(swap):
    """True when the swapped-in food clearly cooks longer than what it replaces (brown rice, barley, pulses to cook from dry)."""
    changes = [swap] if isinstance(swap, dict) else swap or []
    return any(c.get('category') in SLOWER_CATEGORIES or SLOWER_FOOD.search(c.get('candidate_label') or '') for c in changes)


def is_dried_pulse(name, label):
    text = f'{name} {label}'
    return bool(PULSE.search(name) and re.search(r'\bdried\b', text, re.I) and not TINNED.search(text) and not QUICK.search(text))


def change(line, source_line):
    """The swap for one dried-pulse profile line."""
    label = line.get('matched_nutritional_ingredient') or ''
    food = re.sub(r'\bdried\b', '', line['name'].split(',')[0], flags=re.I).strip().lower()
    weight = line.get('weight_g') or 0
    kind = label.split(',')
    if food == 'beans' and len(kind) > 1 and kind[0].lower() == 'beans':  # 'Beans, butter, dried' -> butter beans
        food = f'{kind[1].strip().lower()} beans'
    return {'position': line['position'], 'operation': 'SWAP_FOOD', 'category': 'dried_to_tinned', 'source_line': source_line,
            'matched_label': label, 'candidate_label': f'tinned {food}', 'weight_before_g': weight,
            'weight_after_g': weight if re.search(r'\bboiled\b', label, re.I) else round(weight * COOKED_PER_DRY, 1)}


def faster_row(recipe_id, mode, region, allergens=(), diet=None):
    """An adaptation row that swaps the dried pulses for tinned ones, or None when the recipe has none. No model calls."""
    from recipe_wrangler.tools import fetch_recipe_info as fetch

    from . import fallback
    from .comparison_store import load_active_snapshot
    from .nutrition_adaptation import user_restriction_problems
    from .nutrition_adaptation_llm import STEP_NUMBER, flat_steps
    from .service import _region_to_source

    profile, _ = fallback._profile_lines(recipe_id, region)
    found = [x for x in profile if is_dried_pulse(x.get('name') or '', x.get('matched_nutritional_ingredient') or '')]
    if not found:
        return None
    recipe = fetch.fetch_recipe_info_by_id(recipe_id)
    title = recipe.get('title') or recipe_id
    snapshot = load_active_snapshot(recipe_id, _region_to_source(region), allow_input_estimates=True)
    texts = {i.position: i.original_text or i.name or '' for i in snapshot.ingredients}  # the lines as the recipe writes them
    if user_restriction_problems(list(texts.values()), allergens, diet):
        return None
    changes = [change(x, texts[x['position']]) for x in found]
    foods = ' and '.join(dict.fromkeys(c['candidate_label'] for c in changes))
    new = {c['position']: f"Use {c['candidate_label']} (no added salt) instead of {c['source_line']}" for c in changes}
    steps = [STEP_NUMBER.sub('', s) for s in flat_steps(recipe.get('instructions'))]
    return dict(recipe_id=recipe_id, mode=mode, region=region, version='live', source='live', status='adapted', is_adapted=True, reason_code=None,
                swap=changes, original=dict(title=title, lines=list(texts.values()), steps=steps),
                adapted=dict(title=title, lines=[new.get(p, t) for p, t in texts.items()], steps=steps,
                             changed_positions=[n for n, p in enumerate(texts) if p in new]),
                benefit=dict(facet='time', tip=f'Use {foods} instead of dried: no soaking or long boiling.', tip_source='code', metric={}, swap=[],
                             notes=['Drain and rinse them, and skip the soaking and boiling steps.']),
                provenance={'source': 'live', 'text': 'code_line_only', 'needs_step_review': True})
