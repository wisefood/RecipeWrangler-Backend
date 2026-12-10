"""Read "category, specific food, ..." names (USDA style) in ordinary word order."""
import re

# "Nuts, almonds": the category word adds nothing to the food that follows.
# "Snacks", "Beverages" and "Cereals" stay: they say the record is a product, not the food itself.
_DROP = {"nuts", "spices", "seeds", "fish", "leavening agents", "crustaceans", "mollusks",
         "candies"}
# "Oil, olive": the category is the head noun of the food.
_SUFFIX = {"oil": "oil", "cheese": "cheese", "sauce": "sauce", "soup": "soup", "salt": "salt", "sugars": "sugar",
           "syrups": "syrup", "vinegar": "vinegar", "cream": "cream", "milk": "milk", "beans": "beans",
           "rice": "rice", "peppers": "peppers", "pepper": "pepper", "tea": "tea", "lettuce": "lettuce",
           "mushrooms": "mushrooms"}
# A second part like this describes the category food; it does not name which one.
_NOT_A_KIND = re.compile(r"^(?:raw|cooked|canned|frozen|dried|dry|fresh|mature|low|reduced|nonfat|fat|with|without|"
                         r"ready|prepared|commercial|all|or|and|finely|chopped|sliced|grated|shredded)\b", re.IGNORECASE)
_TRIM = re.compile(r'^(?:separable lean and fat|trimmed to .*|choice|select|prime|all grades)$', re.IGNORECASE)


def natural_food_name(label: str) -> str:
    """Return the name in ordinary word order, or the label unchanged when no rule applies."""
    text = re.sub(r"\s*\(includes foods for usda[^)]*\)", "", label, flags=re.IGNORECASE)
    parts = [p.strip() for p in text.split(",")]
    parts = [p for p in parts if not _TRIM.match(p)]
    lean = any(p.casefold() == "separable lean only" for p in parts)
    parts = [p for p in parts if p.casefold() != "separable lean only"]
    # "Salad dressing, mayonnaise" and "Alcoholic beverage, distilled, vodka": the food is named further on.
    head = [p.casefold() for p in parts]
    if head[0] == "salad dressing" and len(head) > 1 and (head[1] == "mayonnaise" or head[1].endswith(" dressing")):
        parts = parts[1:]
    elif head[:2] == ["alcoholic beverage", "distilled"] and len(head) > 2 and not head[2].startswith("all ("):
        parts = parts[2:]
    if head[:2] == ["sweetener", "syrup"] and len(head) > 2:
        parts = [f"{head[2]} syrup", *parts[3:]]
    dropped = len(parts) > 1 and (parts[0].casefold() in _DROP
                                 or parts[0].casefold() == "beverages" and parts[1].casefold() in _SUFFIX)  # tea
    if dropped:
        parts = parts[1:]
    if (len(parts) > 1 and parts[0].casefold() in _SUFFIX and len(parts[1].split()) <= 3
            and not _NOT_A_KIND.match(parts[1])):
        head = _SUFFIX[parts[0].casefold()]
        kind = parts[1].lower()
        parts = [kind if kind.endswith(head) else f"{kind} {head}", *parts[2:]]
    result = ", ".join(parts)
    if lean:
        result = f"lean {result}"
    return result
