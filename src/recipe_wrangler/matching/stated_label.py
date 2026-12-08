"""Second look at gate-passing labels, using the words the source line states."""
import re
from functools import lru_cache
from pathlib import Path

from recipe_wrangler.matching.stated_identity import SourceEvidence

_VOCABULARY = Path(__file__).resolve().parents[1] / 'utils/data/dietary_ingredients.json'


@lru_cache(maxsize=1)
def _source_evidence():
    return SourceEvidence(_VOCABULARY)


def label_key(text):
    """Equal for the same label with comma fields reordered or catalogue notes added."""
    text = re.sub(r"\s*\(includes (?:foods for usda.s food distribution program|usda commodity)\)", '', text.casefold())
    text = re.sub(r'^\s*(?:beverages|cereals ready[- ]to[- ]eat)\s*,\s*', '', text)
    fields = [' '.join(re.findall(r"\d+(?:[.,]\d+)?|[^\W\d_]+|[%+()/]", field)) for field in text.split(',')]
    # "with", "and" and the like bind fields to their order.
    if len(fields) > 2 and not re.search(r'\b(?:with|and|or|without|in)\b', text):
        fields = fields[:1] + sorted(fields[1:])
    return tuple(fields)


def refine(stated, parsed, current, passed, blocked, annotate):
    """(label or None for no match, reason) when the stated line changes the pick, else None.

    `current` is the picked label or None; `passed` are gate-passing labels; `blocked` maps label to rule ids.
    """
    if not (current or passed or blocked):
        return None
    label, reason = current, None
    if not label:
        same = {found for found in passed if ',' in stated and label_key(found) == label_key(stated)}
        if len(same) == 1:
            label, reason = same.pop(), 'same_stated_label'
    checked = _source_evidence().choose(stated, parsed, label, passed, blocked, annotate)
    if checked:
        label, reason = checked
    return (label, reason) if reason and label != current else None
