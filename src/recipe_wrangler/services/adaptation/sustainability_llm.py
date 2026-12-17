"""The model's choice and rewrite for a CO2e swap: the nutrition stage (`nutrition_adaptation_llm`) with CO2e wording and checks.

Moved from the offline script that wrote the stored sustainability rows, so a recipe we do not store gets the same text."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

from . import nutrition_adaptation_llm as L
from . import sustainability_live as sl

CHOICE_SYSTEM = (
    'You are a careful recipe editor. You get a recipe and several candidate swaps that each lower its carbon footprint (kg CO2e per serving). '
    'Choose the ONE candidate that gives the best result a good cook would actually make. Weigh the size of the CO2e saving and whether the '
    'dish still works. Prefer a meaningful saving over a token one. Replacing the main ingredient (for example beef with chicken) is acceptable '
    'when the result is still a sensible dish; the dish is then simply renamed. Do not judge nutrition. Reject a candidate only if it would not '
    'work in the dish. Answer choice=null only if none works. Never invent candidates or numbers. Return JSON only, in the response_schema format.')
OLD_RE = r'\b{}\b(?!\s+(?:stock|cubes?|broth|bouillon|gravy|dripping|extract|chilli|recipe))'  # 'beef stock' stays beef stock
MEATS = r'\b(beef|veal|lamb|mutton|pork|tuna|cod|haddock|pollock|whiting|plaice|prawns?|shrimps?|bacon|ham|salami|pepperoni)\b'


def choice_messages(title, lines, steps, pack):
    user = {'title': title, 'ingredients': [i['text'] for i in lines], 'steps': [f'{i}. {s}' for i, s in enumerate(steps, 1)],
            'candidates': [{'id': c['id'], 'change': c['summary'], 'flags': c['flags'],
                            'co2e_kg_per_serving': f"{c['before_per_serving']['co2_kg']} -> {c['after_per_serving']['co2_kg']}"} for c in pack],
            'response_schema': L.ChoiceOut.model_json_schema()}
    return [{'role': 'system', 'content': CHOICE_SYSTEM}, {'role': 'user', 'content': json.dumps(user, ensure_ascii=False)}]


def candidate_lines(candidate, lines):
    out = L.candidate_lines(candidate, lines)
    half = {ch['position']: ch for ch in candidate['changes'] if ch.get('half_lentils')}
    for o in out:
        if o['position'] in half:
            o.update(suggested_new=sl.half_line(o['old'], half[o['position']]['weight_after_g']), swap=True, scaled=True, partial=True)
    return out


def display_line(old, model_new, suggested_new, swap, candidate_label, matched_label=None, scaled=False, partial=False, weight_g=None):
    return suggested_new if partial else L.display_line(old, model_new, suggested_new, swap, candidate_label, matched_label, scaled, partial, weight_g)


def co2_sentence(candidate):
    """The only text a swap carries: what is replaced by what, and the measured CO2e difference (code, never the model)."""
    return sl.co2_sentence(candidate['changes'][0], candidate['before_per_serving']['co2_kg'], candidate['after_per_serving']['co2_kg'])


def benefit_block(candidate, tip, notes):
    return dict(L.benefit_block(candidate, tip, []), tip=co2_sentence(candidate), tip_source='code', notes=[])


def validate_rewrite(out, title, steps, candidate, changed, lines=None):
    """Nutrition validator, plus: singular/plural title rename, half-lentil swaps keep the meat and mention the lentils, a replaced food is gone from every step."""
    kept = []
    for p in L.validate_rewrite(out, title, steps, candidate, changed, lines):
        m = re.fullmatch(r'title must replace "(.+)" with "(.+)"', p)
        if m and not re.search(rf'\b{m.group(1)}', out.title, re.IGNORECASE) and re.search(rf'\b{m.group(2).rstrip("s")}', out.title, re.IGNORECASE):
            continue
        if m and m.group(1) == 'fish':
            continue  # a generic 'fish' in the title stays when a named white fish replaces it
        kept.append(p)
    texts = [L.STEP_NUMBER.sub('', x.text) for x in out.instructions]
    olds = [L.STEP_NUMBER.sub('', x) for x in steps]
    ch = candidate['changes'][0]
    positions = {c['position'] for c in candidate['changes']}
    others = ' '.join(x['text'] for x in (lines or []) if x['position'] not in positions).casefold()
    old_word = L.food_word(ch.get('source_line') or ch.get('matched_label') or '')
    m_old = re.search(MEATS, (ch.get('source_line') or '') + ' ' + (ch.get('matched_label') or ''), re.IGNORECASE)
    old_name = m_old.group(1).lower() if m_old else None
    if ch.get('half_lentils'):
        for i, (a, b) in enumerate(zip(olds, texts), 1):
            if old_word and re.search(rf'\b{old_word}', a, re.IGNORECASE) and not re.search(rf'\b{old_word}', b, re.IGNORECASE):
                kept.append(f'step {i}: the {old_word} stays in the dish (only half is replaced); keep the word "{old_word}" and add the lentils')
        if not any(re.search(r'\blentil', t, re.IGNORECASE) for t in texts):  # code adds them: the first step that names the meat now says "chicken and lentils"
            for x in out.instructions:
                if re.search(rf'\b{old_word}\w*', x.text, re.IGNORECASE):
                    x.text = re.sub(rf'\b({old_word}\w*)', r'\1 and lentils', x.text, count=1, flags=re.IGNORECASE)
                    break
            else:
                kept.append('mention the lentils in the step where the meat is cooked or added')
    elif old_name and not re.search(OLD_RE.format(old_name), others, re.IGNORECASE) and not re.search(rf'\b{old_name}', ch.get('candidate_label') or '', re.IGNORECASE):
        if re.search(OLD_RE.format(old_name), title, re.IGNORECASE) and re.search(OLD_RE.format(old_name), out.title, re.IGNORECASE):
            kept.append(f'title must replace "{old_name}" with "{L.food_word(ch["candidate_label"])}"')
        for i, t in enumerate(texts, 1):
            if re.search(OLD_RE.format(old_name), t, re.IGNORECASE):
                kept.append(f'step {i} still says "{old_name}" although it was replaced by {L.food_word(ch["candidate_label"])}')
    for i, (a, b) in enumerate(zip(olds, texts), 1):  # 'Put chicken chicken in the pan': a doubled word the original did not have
        dup = {m.group(1).lower() for m in re.finditer(r'\b(\w{3,})\s+\1\b', b, re.IGNORECASE)} - {m.group(1).lower() for m in re.finditer(r'\b(\w{3,})\s+\1\b', a, re.IGNORECASE)}
        if dup:
            kept.append(f'step {i} repeats the word "{min(dup)}"')
    return kept


STAGES = SimpleNamespace(choice_messages=choice_messages, candidate_lines=candidate_lines, display_line=display_line,
                         swap_notes=lambda candidate: [], benefit_block=benefit_block, validate_rewrite=validate_rewrite)


def pack(out):
    """The `sa.adapt` result in the candidate-pack shape the model stage reads (no grades)."""
    found = []
    for i, c in enumerate(out['candidates'], 1):
        saved, name = c['saved_per_serving'], sl.cook_label(c['to_label'], c['source_line'])
        summary = (f"Replace \"{c['source_line']}\" ({c['from_label']}) with {name}: {c['reason']}" if not c['partial'] else
                   f"Replace half of \"{c['source_line']}\" with the same weight of cooked lentils; the meat stays in the dish, so keep the word for the meat "
                   f"in the steps and add the lentils next to it; do not rename the dish")
        main = re.match(r'table:(red_|white_fish|tuna|prawns|ham_|bacon_|salami_)', c['route']) and not c['partial']
        found.append({
            'id': i, 'tier': 'co2', 'summary': summary,
            'changes': [{'position': c['position'], 'operation': 'SWAP_FOOD', 'category': 'protein_swap' if main else 'co2_swap',
                         'source_line': c['source_line'], 'matched_label': c['from_label'], 'candidate_label': name, 'record_label': c['to_label'],
                         'half_lentils': c['partial'], 'weight_before_g': c['weight_before_g'], 'weight_after_g': c['weight_after_g'],
                         'reason': c['reason'], 'from_cf': c['from_cf'], 'to_cf': c['to_cf']}],
            'flags': {'changes_dish_identity': c['changes_dish_identity'], 'indicative': c['indicative'], 'cross_database': False},
            'before_per_serving': {'co2_kg': out['co2_per_serving']}, 'after_per_serving': {'co2_kg': round(out['co2_per_serving'] - saved, 4)},
            'grade_before': '-', 'grade_after': '-'})
    return found
