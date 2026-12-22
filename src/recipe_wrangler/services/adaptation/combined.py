"""Adapting for nutrition and sustainability together: pass rules and the balanced choice."""

MIN_POINTS, MIN_CO2_CUT, MAX_EXTRA_KCAL = 3, 0.10, 100
MIN_GAIN_POINTS = 1  # a swap must improve the Nutri-Score by at least this many points (owner, 9 Dec: both goals must get better; similar recipes keep MIN_POINTS)
# Modes with the Cheaper goal, except all three goals together: (points a swap must gain, share of CO2e it must cut). 0 means no worse.
KEEP = {'cost': (0, 0), 'nutrition_cost': (MIN_GAIN_POINTS, 0), 'sustainability_cost': (0, MIN_CO2_CUT)}
SCORE_NUTRIENTS = ('energy_kcal', 'sugar_g', 'saturated_fat_g', 'sodium_mg', 'protein_g', 'fibre_g')  # a missing one would count as zero


def passes(letter_before, letter_after, points_before, points_after, co2_before, co2_after, kcal_before, kcal_after, need_co2=True, keep=None):
    """CO2e and energy are per serving. A missing value never counts as an improvement.
    keep: a mode of KEEP; a goal the user did not pick only may not get worse (owner, 21 and 22 Dec)."""
    min_points, min_cut = KEEP[keep] if keep else (MIN_GAIN_POINTS, MIN_CO2_CUT)
    if letter_after > letter_before or points_before - points_after < min_points:
        return False
    if kcal_before is None or kcal_after is None or kcal_after > kcal_before + MAX_EXTRA_KCAL:
        return False
    if not need_co2:
        return True
    return bool(co2_before) and co2_after is not None and co2_after <= (1 - min_cut) * co2_before + 1e-9


def passes_one_goal(letter_before, letter_after, points_before, points_after, co2_before, co2_after, kcal_before, kcal_after):
    """Only for a recipe no change improves on both goals. Fix the weak goal and leave the good one alone (owner, 9 Dec): an A recipe must cut
    CO2e by MIN_CO2_CUT and may not score worse; any other recipe must gain MIN_GAIN_POINTS and may not emit more CO2e."""
    if letter_after > letter_before or kcal_before is None or kcal_after is None or kcal_after > kcal_before + MAX_EXTRA_KCAL or not co2_before or co2_after is None:
        return False
    if letter_before == 'A':
        return points_after <= points_before and co2_after <= (1 - MIN_CO2_CUT) * co2_before + 1e-9
    return points_before - points_after >= MIN_GAIN_POINTS and co2_after <= co2_before + 1e-9


def choose(candidates):
    """Drop dominated candidates, rank the rest on each goal, take the one whose worse rank is best."""
    goals = ('points_gained', 'co2_cut')
    front = [a for a in candidates if not any(all(b[g] >= a[g] for g in goals) and any(b[g] > a[g] for g in goals) for b in candidates)]

    def key(a):
        ranks = sorted(1 + sum(b[g] > a[g] for b in front) for g in goals)
        return ranks[1], ranks[0], a['n_changes'], a['id']

    return min(front, key=key, default=None)


def _nutrition_change(part, values_by_id, lines, factor):
    """{position: (parts for the nutrition evaluator, change in recipe kg CO2e or None)} for one nutrition-engine change, or None if unusable."""
    if part['operation'] == 'INCREASE_VEG' or part.get('category') == 'half_wholemeal_flour':
        return None
    positions = part['position'] if isinstance(part['position'], list) else [part['position']]
    afters = part.get('weight_after_g')
    afters = afters if isinstance(afters, list) else [afters] * len(positions)
    out = {}
    for position, after in zip(positions, afters):
        weight, cf = lines[position]
        after = weight if after is None else after  # a product or part swap keeps the amount
        if part['operation'] == 'REDUCE_AMOUNT':
            out[position] = ([(after, None)], None if cf is None else (after - weight) / 1000 * cf)
            continue
        values = values_by_id.get(part.get('candidate_id'))
        new_cf = factor(part.get('candidate_label') or '', part.get('candidate_id'))
        if not values or any(values.get(k) is None for k in SCORE_NUTRIENTS):
            return None
        out[position] = ([(after, values)], None if cf is None or new_cf is None else (after * new_cf - weight * cf) / 1000)
    return out


def _sustainability_change(c, serves):
    values = c.get('to_values')
    if c.get('partial') or not values or any(values.get(k) is None for k in SCORE_NUTRIENTS):
        return None
    return {c['position']: ([(c['weight_after_g'], values)], -c['saved_per_serving'] * serves)}  # the engine's own saving (edible weight for bone-in meat)


def substitute(pack, sustainability_candidates, evaluate, lines, values_by_id, factor, co2_total, serves, need_co2=True, one_goal=False, price_ok=None, keep=None):
    """The best change to the recipe itself, or None. Singles from both engines, then one nutrition plus one sustainability change.

    pack: adapt_snapshot()['candidate_pack']; sustainability_candidates: sa.adapt()['candidates']; evaluate: make_evaluator()['evaluate'];
    lines: {position: (weight_g, kg CO2e per kg or None)}; factor(label, candidate_id) -> kg CO2e per kg or None; co2_total: recipe kg CO2e or None.
    one_goal: the rule of `passes_one_goal`; the choice is the biggest gain on the weak goal ('goal' in the result says which).
    keep: a mode of KEEP, for the rule of `passes`."""
    nutrition, green = [], []
    for option in pack:
        edits = [_nutrition_change(p, values_by_id, lines, factor) for p in option['changes']]
        if all(edits):
            nutrition.append((f"n{option['id']}", {k: v for e in edits for k, v in e.items()}, option['changes']))
    for n, c in enumerate(sustainability_candidates):
        edit = _sustainability_change(c, serves)
        if edit:
            green.append((f's{n}', edit, [c]))
    pairs = [(f'{a[0]}+{b[0]}', {**a[1], **b[1]}, a[2] + b[2]) for a in nutrition for b in green if not set(a[1]) & set(b[1])]
    passing = []
    for name, edit, changes in nutrition + green + pairs:
        if price_ok is not None and not price_ok(changes):
            continue
        r = evaluate({position: parts for position, (parts, _) in edit.items()}, {})
        deltas = [d for _, d in edit.values()]
        co2_after = None if co2_total is None or any(d is None for d in deltas) else co2_total + sum(deltas)
        before, after = r['before_per_serving'].get('energy_kcal'), r['after_per_serving'].get('energy_kcal')
        args = (r['grade_before'][-1], r['grade_after'][-1], r['score_before'], r['score_after'], co2_total, co2_after, before, after)
        if not (passes_one_goal(*args) if one_goal else passes(*args, need_co2, keep)):
            continue
        cut = (co2_total - co2_after) / co2_total if co2_total and co2_after is not None else None
        passing.append(dict(id=name, n_changes=len(changes), points_gained=r['score_before'] - r['score_after'], co2_cut=cut if need_co2 else 0,
                            co2_change_pct=None if cut is None else -100 * cut, kcal_change=after - before, grade_before=r['grade_before'][-1],
                            grade_after=r['grade_after'][-1], goal='sustainability' if r['grade_before'][-1] == 'A' else 'nutrition', changes=[{k: v for k, v in c.items() if k != 'to_values'} for c in changes]))
    if one_goal:
        return min(passing, key=lambda a: (-a['co2_cut' if a['goal'] == 'sustainability' else 'points_gained'], a['n_changes'], a['id']), default=None)
    return choose(passing)
