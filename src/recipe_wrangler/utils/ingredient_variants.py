"""The singular and plural forms of an ingredient name, for an index that does not stem.

The recipe index analyses ``ingredients.name`` with ``default_text`` (standard
tokenizer, lowercase, asciifolding): no stemming, so ``lentil`` and
``lentils`` are two different words to it and a phrase query for one never
matches the other. On prod (recipes_v8_20261211, 2026-12-26) ``lentil``
matched 5 recipes and ``lentils`` 271, so "lentil soup" with lentil as a
required ingredient found almost nothing, and "no mushrooms" read as
``mushroom`` left the 568 recipes listing "mushrooms" in.

The extractor emits singular names and members type either number, so a
query has to match both. These rules are enough for ingredient nouns; they are
not a general inflector:

* only the last word changes ("red lentil" <-> "red lentils");
* singular -> plural: ``+s``; ``+es`` after s, x, z, ch, sh; consonant + y ->
  ``ies``; i -> ``is`` and ``ies`` (chilli); a small irregular table
  (leaf/leaves, tomato/tomatoes, ...);
* plural -> singular: ``ies`` -> ``y``, ``ie`` and ``i`` (berries, cookies,
  chillies);
  ``oes``/``ches``/``shes``/``xes``/``zes``/``sses`` drop ``es``; any other
  final ``s`` is dropped unless the word ends in ss, us or is (hummus,
  couscous, swiss);
* mass nouns are not inflected at all ("fish", "rice", "flour", "olive oil");
* a plural is never reduced to a singular that names something wider:
  "peppers" never becomes "pepper" (black pepper is in most savoury recipes),
  "olives" never "olive" (olive oil), "greens" never "green", "beans" never
  "bean" (vanilla bean). The singular *input* still gets its plural, so
  "pepper" also matches "peppers".

A form the corpus does not use simply matches nothing, so the cost of an odd
form is one more clause. The proper fix is a stemmed subfield, which needs a
mapping change and a reindex.
"""

from __future__ import annotations

from typing import Any

#: Never inflected. Mass nouns whose other number is not a word anyone writes
#: ("rices", "fishes") or whose final s is not a plural (hummus, molasses).
UNINFLECTED: frozenset[str] = frozenset({
    "fish", "shellfish", "seafood", "rice", "hummus", "houmous", "couscous",
    "asparagus", "citrus", "molasses", "quinoa", "bulgur", "flour", "sugar",
    "salt", "water", "milk", "butter", "cream", "oil", "vinegar", "honey",
    "yogurt", "yoghurt", "garlic", "broccoli", "spinach", "celery", "pasta",
    "polenta", "tofu", "tempeh", "beef", "pork", "lamb", "veal", "venison",
    "salmon", "tuna", "cod", "haddock", "trout", "squid", "cress",
    "watercress", "swiss", "feta", "ricotta", "mozzarella", "parmesan",
})

#: Plurals that are never reduced to their singular: the singular, alone,
#: names something wider than the plural does. Only a one-word name is
#: protected; "bell peppers" -> "bell pepper" is safe.
NO_SINGULAR: frozenset[str] = frozenset({
    "peppers",  # "pepper" matches black pepper
    "olives",   # "olive" matches olive oil
    "greens",   # "green" matches green beans, green chilli, green onion
    "beans",    # "bean" matches vanilla bean, bean sprouts
    "spirits", "bitters", "sweets",
})

#: Singular -> plural forms the suffix rules get wrong.
IRREGULAR_PLURALS: dict[str, tuple[str, ...]] = {
    "leaf": ("leaves",),
    "loaf": ("loaves",),
    "half": ("halves",),
    "tomato": ("tomatoes",),
    "potato": ("potatoes",),
    "mango": ("mangoes", "mangos"),
}
_IRREGULAR_SINGULARS: dict[str, str] = {
    plural: singular
    for singular, plurals in IRREGULAR_PLURALS.items()
    for plural in plurals
}

_VOWELS = "aeiou"


def _looks_plural(word: str) -> bool:
    if word in _IRREGULAR_SINGULARS:
        return True
    return len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is"))


def _plurals(word: str) -> list[str]:
    if word in IRREGULAR_PLURALS:
        return list(IRREGULAR_PLURALS[word])
    if word.endswith("y") and len(word) > 2 and word[-2] not in _VOWELS:
        return [f"{word[:-1]}ies"]
    if word.endswith(("s", "x", "z", "ch", "sh")):
        return [f"{word}es"]
    if word.endswith("i"):
        return [f"{word}s", f"{word}es"]  # chillis and chillies
    return [f"{word}s"]


def _singulars(word: str) -> list[str]:
    if word in _IRREGULAR_SINGULARS:
        return [_IRREGULAR_SINGULARS[word]]
    if word.endswith("ies") and len(word) > 4:
        # berries -> berry, cookies -> cookie, chillies -> chilli
        return [f"{word[:-3]}y", f"{word[:-3]}ie", f"{word[:-3]}i"]
    if word.endswith(("oes", "ches", "shes", "xes", "zes", "sses")):
        return [word[:-2]]
    return [word[:-1]]


def ingredient_name_variants(name: object) -> tuple[str, ...]:
    """``name`` (lower-cased, spaces folded) first, then its other number forms.

    Empty for an empty name.
    """
    text = " ".join(str(name or "").casefold().split())
    if not text:
        return ()
    head, _, last = text.rpartition(" ")
    if last in UNINFLECTED or not last.isalpha():
        return (text,)
    if _looks_plural(last):
        others = [] if text in NO_SINGULAR else _singulars(last)
    else:
        others = _plurals(last)
    forms = [text, *(f"{head} {word}".strip() for word in others)]
    return tuple(dict.fromkeys(forms))


def ingredient_phrase_query(field: str, name: object) -> dict[str, Any]:
    """A query matching ``name`` in either number on one analysed text field.

    One ``match_phrase`` when the name has a single form, otherwise a ``bool``
    ``should`` of one phrase per form with ``minimum_should_match: 1``. The
    caller wraps it (``nested``, ``must_not``) as the index needs.
    """
    forms = ingredient_name_variants(name) or (str(name or ""),)
    phrases = [{"match_phrase": {field: form}} for form in forms]
    if len(phrases) == 1:
        return phrases[0]
    return {"bool": {"should": phrases, "minimum_should_match": 1}}


__all__ = [
    "IRREGULAR_PLURALS",
    "NO_SINGULAR",
    "UNINFLECTED",
    "ingredient_name_variants",
    "ingredient_phrase_query",
]
