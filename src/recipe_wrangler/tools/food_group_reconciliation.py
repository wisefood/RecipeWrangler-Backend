"""Keep a search question's required food groups consistent with the rest of it.

``food_groups`` is a hard "must contain" filter: a recipe matches only if it
has at least one of the listed groups. The model that reads the question
sometimes files a group the user wants to *avoid* there. On 2026-12-26
"warming lentil soup without dairy for a cold evening, under 40 minutes" came
back as ``diet=[dairy_free]`` and ``food_groups=[dairy]``: a dairy-free recipe
that contains dairy, so the search returned nothing while "lentil soup" alone
returned 28.

This module fixes the reading deterministically, without a model call. It runs
on every reading the search uses, the fresh ones and the ones from the
extraction cache, so a wrong reading already cached is corrected when it is
read and needs no flush. It is not part of the cached value, so its rules can
change without moving the cache key.

A required group is dropped when the same reading rules it out:

* a diet tag that excludes the whole group (vegan: dairy, eggs, meat, poultry,
  fish, seafood; vegetarian: meat, poultry, fish, seafood; pescatarian: meat,
  poultry; dairy-free: dairy; nut-free: nuts and seeds);
* allergen exclusions that cover the whole group (milk: dairy, egg: eggs,
  fish: fish, both crustaceans and molluscs: seafood, both peanuts and tree
  nuts: nuts and seeds). One kind alone leaves the group: "seafood risotto,
  allergic to prawns" still wants mussels and squid;
* an excluded ingredient that *names* the group ("dairy", "eggs", "meat").
  A single food does not: "seafood without mussels" keeps seafood, and
  "dairy dessert without milk" can still have cheese;
* a negation of the group's own word in the question: "without dairy",
  "no meat", "dairy-free", "free of eggs", "leave out the fish", "skip nuts",
  "meatless", "non-dairy", "egg allergy". Deliberately narrow and English
  only: the word has to follow the cue directly (or through a list of other
  group words, "without dairy or eggs") and be followed by the end of a
  phrase, so "dairy-rich", "no added sugar", "without fish sauce" and
  "no egg noodles" negate nothing.

When the question negates a group and nothing in the reading excludes it (no
diet, allergen or excluded ingredient for it), the matching exclusion is
added, so "without dairy" excludes dairy instead of only no longer requiring
it. Only where the mapping is unambiguous: dairy
becomes the ``dairy_free`` diet, nuts the ``nut_free`` diet (both are pure
allergen-absence rules), eggs, fish and shellfish their allergens. "No meat"
adds nothing: it does not say whether fish or poultry are fine, and there is
no allergen for meat.

Only the question's own reading is reconciled. Filters the caller chose (chips,
a member's profile) are left as they are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from recipe_wrangler.utils.diet_tags import DIET_TAG_NAMES
from recipe_wrangler.utils.food_ontology import normalize_allergen_names

# --------------------------------------------------------------------------- #
# What rules a group out
# --------------------------------------------------------------------------- #

#: Food groups a recipe with this diet tag cannot contain. Keyed by the
#: closed diet vocabulary (``DIET_TAG_NAMES``); the tests check every tag is
#: either here or in ``GROUP_NEUTRAL_DIETS``, and every group is one of
#: ``catalog.vocabularies.FOOD_GROUPS``.
DIET_EXCLUDED_FOOD_GROUPS: dict[str, frozenset[str]] = {
    "vegan": frozenset({"dairy", "eggs", "meat", "poultry", "fish", "seafood"}),
    "vegetarian": frozenset({"meat", "poultry", "fish", "seafood"}),
    "pescatarian_safe": frozenset({"meat", "poultry"}),
    "dairy_free": frozenset({"dairy"}),
    "nut_free": frozenset({"nuts_and_seeds"}),
}

#: Diet tags that rule out no food group. Gluten-free does not exclude grains:
#: rice, maize, quinoa and buckwheat are grains, and "gluten-free grain bowl"
#: is a real request.
GROUP_NEUTRAL_DIETS: frozenset[str] = frozenset({"gluten_free", "gluten_free_option"})

_DIET_ALIASES: dict[str, str] = {
    "pescatarian": "pescatarian_safe",
    "pescetarian": "pescatarian_safe",
    "dairyfree": "dairy_free",
    "nutfree": "nut_free",
}

#: A group is ruled out when *every* allergen in its set is excluded (the
#: canonical identifiers of ``utils.food_ontology``).
FOOD_GROUP_ALLERGENS: dict[str, frozenset[str]] = {
    "dairy": frozenset({"milk"}),
    "eggs": frozenset({"egg"}),
    "fish": frozenset({"fish"}),
    "seafood": frozenset({"crustacean_shellfish", "molluscs"}),
    "nuts_and_seeds": frozenset({"peanut", "tree_nut"}),
}

#: Words that name a whole food group (single nouns in the singular). Used
#: for excluded ingredients (an exact match after folding) and for negations
#: in the question (plural forms included).
FOOD_GROUP_WORDS: dict[str, tuple[str, ...]] = {
    "dairy": ("dairy", "dairy product"),
    "eggs": ("egg",),
    "meat": ("meat", "red meat"),
    "poultry": ("poultry",),
    "fish": ("fish",),
    "seafood": ("seafood", "shellfish"),
    "nuts_and_seeds": ("nuts and seeds", "nut"),
    "legumes": ("legume", "pulse"),
    "grains": ("grain",),
    # Not "veg" or "veggie": both also mean vegetarian ("non-veg", "veggie
    # burger").
    "vegetables": ("vegetable",),
    "fruit": ("fruit",),
    "herbs_and_spices": ("herbs and spices", "herb", "spice"),
    "sugars": ("sugar",),
}

#: What a negated group adds when nothing in the reading excludes it yet.
NEGATION_ADDS_DIET: dict[str, str] = {
    "dairy": "dairy_free",
    "nuts_and_seeds": "nut_free",
}
NEGATION_ADDS_ALLERGENS: dict[str, tuple[str, ...]] = {
    "eggs": ("egg",),
    "fish": ("fish",),
    "seafood": ("crustacean_shellfish", "molluscs"),
}


# --------------------------------------------------------------------------- #
# Folding
# --------------------------------------------------------------------------- #

def _fold(value: object) -> str:
    """Lower-case words separated by single spaces ("Dairy-Products" -> "dairy products")."""
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("ies"):
        return f"{word[:-3]}y"
    if len(word) > 3 and word.endswith(("ches", "shes", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _singular_phrase(value: object) -> str:
    words = _fold(value).split()
    if not words:
        return ""
    words[-1] = _singular(words[-1])
    return " ".join(words)


def _plural(word: str) -> str:
    if word.endswith("y") and len(word) > 2 and word[-2] not in "aeiou":
        return f"{word[:-1]}ies"
    if word.endswith(("s", "sh", "ch", "x")):
        return f"{word}es"
    return f"{word}s"


def canonical_diet(value: object) -> str:
    key = "_".join(_fold(value).split())
    return _DIET_ALIASES.get(key) or _DIET_ALIASES.get(key.replace("_", "")) or key


_GROUP_BY_WORD: dict[str, str] = {
    word: group for group, words in FOOD_GROUP_WORDS.items() for word in words
}


def _group_named_by(text: object) -> str | None:
    """The food group a word or phrase names as a whole ("Eggs" -> eggs), or None."""
    return _GROUP_BY_WORD.get(_fold(text)) or _GROUP_BY_WORD.get(_singular_phrase(text))


# --------------------------------------------------------------------------- #
# Negation in the question
# --------------------------------------------------------------------------- #

def _word_pattern(word: str) -> str:
    """One group word, singular or plural, spaces matching space, hyphen or underscore."""
    parts = word.split()
    last = parts[-1]
    forms = sorted({last, _plural(last)}, key=len, reverse=True)
    last_pattern = "(?:" + "|".join(map(re.escape, forms)) + ")"
    return r"[\s_-]+".join([*map(re.escape, parts[:-1]), last_pattern])


#: Any group word; longest first, so "shellfish" wins over "fish".
_GROUP_WORD_STEM = "(?:" + "|".join(
    _word_pattern(word) for word in sorted(_GROUP_BY_WORD, key=len, reverse=True)
) + ")"
_GROUP_WORD = _GROUP_WORD_STEM + r"\b"

_CUE = (
    r"(?:without|w/o|w/out|no|free[\s-]+(?:of|from)|leave[\s-]+out|leaving[\s-]+out|"
    r"skip|skipping|avoid|avoiding|exclude|excluding|"
    r"allergic[\s-]+to|allergy[\s-]+to|intolerant[\s-]+to)"
)
_DETERMINER = r"(?:(?:any|the|all)\s+)?"
_ITEM = _DETERMINER + _GROUP_WORD
_CONJUNCTION = r"(?:or|and|nor|&)"

#: What may follow a negated group word. A noun there makes the word a
#: modifier ("fish sauce", "egg noodles", "vegetable oil", "dairy-rich"), and
#: then the group is not what is negated.
_PHRASE_END = (
    r"(?=\s*(?:$|[,.;:!?)\]])|\s+(?:\d|"
    r"(?:or|and|nor|but|for|under|over|below|within|in|at|on|with|without|"
    r"please|that|which|so|as|to|if|when|because|then|either|too|whatsoever|"
    r"allowed|included|at\s+all|recipes?|dishes?|meals?|ideas?|options?|"
    r"products?|ingredients?|max|maximum|less|than|tonight|today|thanks?)\b))"
)

_LEFT_NEGATION = re.compile(
    rf"\b{_CUE}[\s-]+{_ITEM}"
    rf"(?:(?:\s*,\s*{_ITEM})*\s*,?\s+{_CONJUNCTION}\s+{_ITEM})?"
    rf"{_PHRASE_END}"
)
#: Adjectives that negate the word they are made of ("dairy-free cheese",
#: "eggless cake", "non-dairy milk", "no-dairy pancakes", "egg allergy").
#: They describe the dish or ingredient as without the group, so no phrase
#: end is needed after them.
_ADJECTIVE_NEGATION = re.compile(
    rf"\b(?:non[\s-]?|no-){_GROUP_WORD}|"
    rf"\b{_GROUP_WORD_STEM}(?:[\s-]?free\b(?![\s-]*range)|-?less\b|"
    rf"\s+(?:allergy|allergies|allergic|intolerance|intolerant)\b)"
)
_GROUP_WORD_RE = re.compile(rf"\b{_GROUP_WORD_STEM}")
_DASHES = re.compile("[\u2010-\u2015\u2212]")


def negated_food_groups(question: str) -> dict[str, str]:
    """Food groups the question says to avoid, each with the phrase that said so."""
    text = " ".join(_DASHES.sub("-", str(question or "")).casefold().split())
    found: dict[str, str] = {}
    for pattern in (_LEFT_NEGATION, _ADJECTIVE_NEGATION):
        for match in pattern.finditer(text):
            phrase = match.group(0)
            # "nondairy": the group word has no boundary of its own.
            for word in _GROUP_WORD_RE.findall(re.sub(r"^(?:non[\s-]?|no-)", "", phrase)):
                group = _group_named_by(word)
                if group and group not in found:
                    found[group] = phrase.strip()
    return found


# --------------------------------------------------------------------------- #
# Reconciliation
# --------------------------------------------------------------------------- #

def _diet_groups(diets: Iterable[object]) -> dict[str, str]:
    out: dict[str, str] = {}
    for diet in diets or ():
        tag = canonical_diet(diet)
        for group in sorted(DIET_EXCLUDED_FOOD_GROUPS.get(tag, ())):
            out.setdefault(group, f"diet:{tag}")
    return out


def _allergen_groups(allergens: Iterable[object]) -> dict[str, str]:
    excluded = set(normalize_allergen_names(list(allergens or ())))
    return {
        group: "allergens:" + "+".join(sorted(needed))
        for group, needed in FOOD_GROUP_ALLERGENS.items()
        if needed <= excluded
    }


def _excluded_ingredient_groups(ingredients: Iterable[object]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in ingredients or ():
        group = _group_named_by(item)
        if group:
            out.setdefault(group, f"excluded:{_fold(item)}")
    return out


def contradicted_food_groups(question: str, reading: Mapping[str, Any]) -> dict[str, str]:
    """Every food group this question and its reading rule out, with the reason.

    A group in here must never be a required ``food_groups`` value of the same
    search, whether the model emitted it or a later recovery step found the
    word in the question.
    """
    out: dict[str, str] = {}
    for source in (
        _diet_groups(reading.get("diet") or ()),
        _allergen_groups(reading.get("allergens") or ()),
        _excluded_ingredient_groups(reading.get("excluded_ingredients") or ()),
        {group: f"question:{phrase}" for group, phrase in negated_food_groups(question).items()},
    ):
        for group, reason in source.items():
            out.setdefault(group, reason)
    return out


@dataclass
class Reconciliation:
    """What ``reconcile_reading`` changed (empty when nothing)."""

    dropped_food_groups: dict[str, str] = field(default_factory=dict)
    added_diet: list[str] = field(default_factory=list)
    added_allergens: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.dropped_food_groups or self.added_diet or self.added_allergens)

    def as_log(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in (
                ("dropped_food_groups", self.dropped_food_groups),
                ("added_diet", self.added_diet),
                ("added_allergens", self.added_allergens),
            )
            if value
        }


def reconcile_reading(
    question: str,
    reading: Mapping[str, Any],
) -> tuple[dict[str, Any], Reconciliation]:
    """The reading with contradicted food groups removed, and what changed.

    ``reading`` is the extractor's ``query_constraints`` (fresh or cached); it
    is not modified. Idempotent: reconciling a reconciled reading changes
    nothing.
    """
    out = dict(reading)
    change = Reconciliation()
    diet = list(out.get("diet") or [])
    allergens = list(out.get("allergens") or [])

    # 1. "Without dairy" must exclude dairy: add the unambiguous exclusion when
    #    the model extracted nothing at all for that group. An excluded
    #    ingredient naming it counts: that is the model's own way of saying
    #    "no nuts", and it is not this step's to second-guess.
    covered = {
        **_diet_groups(diet),
        **_allergen_groups(allergens),
        **_excluded_ingredient_groups(out.get("excluded_ingredients") or ()),
    }
    for group in negated_food_groups(question):
        if group in covered:
            continue
        tag = NEGATION_ADDS_DIET.get(group)
        if tag and tag not in diet and tag in DIET_TAG_NAMES:
            diet.append(tag)
            change.added_diet.append(tag)
        for allergen in NEGATION_ADDS_ALLERGENS.get(group, ()):
            if allergen not in allergens:
                allergens.append(allergen)
                change.added_allergens.append(allergen)
    if change.added_diet:
        out["diet"] = diet
    if change.added_allergens:
        out["allergens"] = allergens

    # 2. A group the reading rules out cannot also be required.
    contradicted = contradicted_food_groups(question, out)
    kept: list[Any] = []
    for value in out.get("food_groups") or []:
        reason = contradicted.get("_".join(_fold(value).split()))
        if reason:
            change.dropped_food_groups[str(value)] = reason
        else:
            kept.append(value)
    if change.dropped_food_groups:
        out["food_groups"] = kept
    return out, change


__all__ = [
    "DIET_EXCLUDED_FOOD_GROUPS",
    "FOOD_GROUP_ALLERGENS",
    "FOOD_GROUP_WORDS",
    "GROUP_NEUTRAL_DIETS",
    "Reconciliation",
    "contradicted_food_groups",
    "negated_food_groups",
    "reconcile_reading",
]
