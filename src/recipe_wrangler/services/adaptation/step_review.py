"""An LLM checks that the steps of a swap still fit, and corrects them when they do not. Used live (`stored_swaps`) and by
scripts/adaptation/review_steps.py."""
import json
import re

from pydantic import BaseModel, ConfigDict, Field

from .nutrition_adaptation_llm import quantities

SYSTEM = (
    'You review a recipe adaptation. A food was swapped for another (or an amount was cut) and the ingredient lines are already changed. '
    'Decide whether the recipe steps still fit the adapted recipe: no step may name a removed food or an old amount, and the swap must not '
    'make a time, temperature or method in the steps wrong (for example chicken cooks faster than lamb, brown rice slower than white, '
    'lentils need simmering). Return JSON in the response_schema format. steps_fit=true when nothing needs to change. Otherwise steps_fit=false, '
    'problems lists what is wrong, and steps gives ALL steps again, exactly one per input step in the same order, copied word for word '
    'except the words that must change. Never add a quantity, time or temperature that is not already in the steps or ingredient lines; '
    'when a time or method is wrong, leave the number as it is and say it in notes instead. notes: a short cooking hint for the cook, '
    'only when this swap really changes how long or how the food must be cooked, written for this exact food and with no digits at all; '
    'otherwise an empty list. Do not hedge: report a problem only when you are sure it is one.')


class ReviewOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    steps_fit: bool
    problems: list[str] = Field(default_factory=list)
    steps: list[str] | None = None
    notes: list[str] = Field(default_factory=list)


META = re.compile(r'no change|not needed|was added|unchanged|as requested|as instructed|not in the ingredient|'
                  r'\b(?:remove|omit|delete|skip) (?:this|the|these) steps?\b|\bsteps? (?:should|must|can) be (?:removed|omitted|deleted|skipped)', re.I)


def problems_with(out: ReviewOut, row) -> list[str]:
    bad = []
    if not out.steps_fit:
        if not out.steps or len(out.steps) != len(row['adapted']['steps']):
            bad.append('steps must list exactly one step per input step')
        else:
            # steps the code appended after the original ones (e.g. 'Serve with: ...') are never rewritten
            bad += [f'step {i} was added by the code and must stay as it is' for i, (s, now) in enumerate(zip(out.steps, row['adapted']['steps']), 1)
                    if i > len(row['original']['steps']) and s != now]
            bad += [f'step {i} contains a comment instead of recipe text' for i, s in enumerate(out.steps, 1) if META.search(s) and not META.search(row['adapted']['steps'][i - 1])]
            allowed = quantities(' '.join(row['adapted']['steps'] + row['adapted']['lines']))
            bad += [f'step {i} adds a quantity not in the recipe' for i, s in enumerate(out.steps, 1) if quantities(s) - allowed]
    bad += ['notes must not contain digits' for n in out.notes if re.search(r'\d', n)]
    return bad


def review(client, row, key, system=SYSTEM, schema=ReviewOut):
    user = {'title': row['original']['title'], 'swap': row['swap'], 'ingredient_lines_before': row['original']['lines'],
            'ingredient_lines_after': row['adapted']['lines'], 'steps_before': row['original']['steps'],
            'steps_now': row['adapted']['steps'], 'response_schema': schema.model_json_schema()}
    messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(user, ensure_ascii=False)}]
    client.case = key[:12]
    for _ in range(2):
        try:
            out = schema.model_validate_json(client(messages, schema.__name__, 1500))
            bad = problems_with(out, row) if getattr(out, 'swap_ok', True) else []
        except ValueError as error:
            out, bad = None, [str(error)[:200]]
        if not bad:
            return out
        messages[1]['content'] = json.dumps(dict(user, previous_answer_was_rejected_because=bad), ensure_ascii=False)
    return None


class JudgeOut(ReviewOut):
    swap_ok: bool


JUDGE_SYSTEM = (
    'First decide swap_ok: would a good cook make this swap in this dish? swap_ok=false when the dish would not work or the new food '
    'does not belong in it; then give the reason in problems and leave steps null. Replacing the main ingredient is acceptable when the '
    'result is still a sensible dish. When swap_ok=true, do the review below. ') + SYSTEM
