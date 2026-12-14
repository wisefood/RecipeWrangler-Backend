"""Edible grams per counted piece for Irish profiles, replacing US sizes.

Source: Mål, vekt og porsjonsstørrelser for matvarer / Weights, measures and portion sizes for foods
(Mattilsynet, University of Oslo, Helsedirektoratet; IS-2286, 2015), net weights.
"""
import re

# No potatoes: Norwegian ones are 55 g, while Irish recipes state about 150 g for a medium potato.
# Three values are small, medium, large. One value applies only when the line states no small/large size.
_GRAMS = {
    'apple': (90, 125, 165), 'carrot': (55, 80, 125), 'orange': (115, 195, 275),
    'onion': 160, 'pepper': 145, 'courgette': 285, 'aubergine': 285, 'tomato': 95, 'cherry tomato': 15,
    # Chicken: 130 g, not the Norwegian 175 g. Irish lab recipes state 130 g per medium fillet ("2 medium chicken fillets
    # (260g)", "4 skinless chicken breasts, 520g"); Irish packs agree (Dunnes 3 fillets 375 g, SuperValu counter fillet 145 g).
    'chicken breast': 130, 'chicken fillet': 130, 'chicken breast fillet': 130, 'cod fillet': 125,
    'broccoli': 395, 'cauliflower': 480, 'lemon': 80, 'banana': 120, 'mushroom': 18,
}
_PLURAL = {'tomatoes': 'tomato'}
_ADJECTIVES = {'small', 'medium', 'large', 'sized', 'red', 'green', 'yellow', 'orange', 'ripe', 'fresh', 'whole', 'bell',
               'button', 'skinless', 'boneless', 'and', 'of', 'a', 'head'}
_FRACTIONS = {'½': .5, '⅓': 1 / 3, '¼': .25, '¾': .75}
_COUNT = re.compile(r'^\s*(?:(\d+)/(\d+)|(\d+)\s*([½⅓¼¾])?|([½⅓¼¾])|(a|one)\b)(?![\d.,]|\s*(?:x|×|-|g\b|kg\b))')
# What may follow the food name; "juice", "puree" and the like name another food.
_AFTER = re.compile(r'\s*(?:$|[,(;]|[-–]\s|(?:cut|chopped|sliced|diced|peeled|grated|washed|halved|quartered|trimmed|deseeded|de-seeded)\b)')


def piece_grams(line: str) -> float | None:
    """Total edible grams for a line counting whole pieces of a listed food, else None."""
    text = (line or '').casefold()
    count = _COUNT.match(text)
    # A stated size (ounces, cups) wins; green onions are spring onions.
    if not count or re.search(r'\d\s*(?:g|kg|ml)\b|\b(?:juice|juiced|zest|oz|ounces?|lbs?|pounds?|cups?|green onions?|shallots?)\b', text):
        return None
    top, bottom, whole, tail, fraction, _ = count.groups()
    number = int(top) / int(bottom) if top else int(whole) + _FRACTIONS.get(tail, 0) if whole else _FRACTIONS.get(fraction, 1)
    words = list(re.finditer(r'[a-z]+', text[count.end():]))
    rest = text[count.end():]
    for start, first in enumerate(words):
        for length in (3, 2, 1):
            part = words[start:start + length]
            if len(part) < length:
                continue
            food = ' '.join(_PLURAL.get(w[0], w[0].removesuffix('s')) for w in part)
            if food in _GRAMS and _AFTER.match(rest[part[-1].end():]):
                grams = _GRAMS[food]
                size = next((w[0] for w in words[:start] if w[0] in {'small', 'large'}), None)
                if isinstance(grams, tuple):
                    grams = grams[{'small': 0, None: 1, 'large': 2}[size]]
                elif size:
                    return None
                return number * grams
        if first[0] not in _ADJECTIVES:
            return None
    return None
