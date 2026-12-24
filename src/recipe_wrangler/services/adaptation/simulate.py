"""/simulate: the user swaps foods, changes grams or removes lines and sees nutrition, CO2e and cost before and after.

Deterministic; only the steps of "Show full recipe" call a model. Scoring reuses the production recalculation (`make_evaluator`), CO2e the AGRIBALYSE factors of the
sustainability engine, cost the recipe cost calculator (a verdict on the edited lines, never a price). Targets are the single-food records of the release with a CO2e factor and known energy, sugar,
saturated fat and sodium (after the reviewed fills and two safe rules): a blank counted as zero would fake a healthier swap. The role rule is looser
than the engines' (a user may swap prawns for chicken or chickpeas), but water, ready dishes, drinks and vague records are never offered."""
from __future__ import annotations

import difflib
import json
import logging
import math
import os
import re
import threading
import time
from collections import Counter
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field

from recipe_wrangler.matching.reviewed_aliases import RECORD_FILLS
from recipe_wrangler.utils.fruit_vegetable_content import is_fruit_vegetable_legume_or_nut

from . import nutrition_adaptation as na
from . import sustainability_adaptation as sa
from . import sustainability_live as sl
from . import nutrition_adaptation_llm as llm
from .nutrition_adaptation_llm import flat_steps, retitle
from .food_roles import COMPATIBLE, NEVER_TARGET, OFFAL_SOURCE, PROCESSED_MEAT, VAGUE_TARGET, content_words, is_compound, role_of
from .stored_swaps import _Hosted

MAIN_ROLES = {'red_meat', 'poultry', 'fish', 'shellfish', 'legume', 'egg', 'cheese'}
PROTEIN = {'red_meat', 'poultry', 'fish', 'shellfish', 'legume'}  # a main protein may become any other
LAST = {None, 'herb_spice', 'stock'}  # seasonings and unknown foods (water) go to the end of the list
SAUCE = re.compile(r'\bsauce\b', re.I)  # 'Cheddar sauce' is a cheese by role but not a cheese to cook with
# prepared or non-food records the role regex files under a food ('chicken feed', 'Cod, in batter, fried, takeaway', 'Chicken fat')
NOT_OFFERED = re.compile(r'\b(baby ?food|feed|gravy|suet|blood|lard|tallow|breaded|battered|batter|coated|takeaway|nuggets?)\b|^fat\b|\b(chicken|pork|beef|duck|goose)\s+fat$', re.I)
# whole dishes whose first food word gives them a food role ('CHICKEN TIKKA' reads as poultry); 'Lasagne pasta' and risotto rice stay
DISH = re.compile(r'\b(tikka|bolognese|meat ?balls?|meat ?loaf|moussaka|omelettes?|quiche|paella|dumplings?|nacho bake|schnitzel|stroganoff|bourguigno\w*|'
                  r'wellington|carbonnade|chasseur|fricassee|enchiladas?|cannelloni|kheema|kofta|samosas?|gyros|souffle|crumble|hash|pilau|bhaji|'
                  r'fondue|beef olives|sweet and sour|coronation chicken|lentil roast|fish ?cakes?|fish fingers|salmon loaf|trout loaf|scotch broth|barbecue style|'
                  r'banana split|peach melba|in mayonnaise|w/ mayonnaise|egg nog|chickpea balls|bean ball|gruel|creme anglaise|peanutsauce)\b|'
                  r'^lasagne\b(?! pasta)|^risotto(?! rice)\b|^flan\b|^chilli, vegetable', re.I)
NOT_FVL = {'red_meat', 'poultry', 'fish', 'shellfish', 'egg', 'cheese', 'milk', 'yogurt', 'cream', 'spread_fat'}
APPROVED_OIL = re.compile(r'\b(olive|rapeseed|canola|walnut)\b', re.I)  # the oils Nutri-Score counts in the fruit/vegetable share
# Nutri-Score negative item -> detail key and the words for it; on equal points the first one wins (energy is the least actionable)
NEGATIVE = {'saturated_fats': ('saturated_fat_g', 'saturated fat'), 'sodium': ('sodium_mg', 'salt'), 'sugar': ('sugar_g', 'sugar'),
            'energy': ('energy_kcal', 'energy')}
REQUIRED = ('energy_kcal', 'sugar_g', 'saturated_fat_g', 'sodium_mg')  # blank fibre or protein counted as zero only makes a swap look worse
PLAIN_ANIMAL = {'red_meat', 'poultry', 'fish', 'shellfish'}
DRY_PULSE = re.compile(r'^(?!.*\b(cooked|boiled|canned|tinned|drained|sprout\w*)\b).*\b(dried|dry|raw)\b', re.I)
SALT = re.compile(r'^(?!.*\b(stock|bouillon|cube)\b).*\bsalt\b', re.I)
# Lines food_roles leaves without a role; only for /simulate, so the engines keep their own rules
LINE_ROLES = [(role, re.compile(rx, re.I)) for role, rx in (
    ('herb_spice', r'\b(bay|marjoram|tarragon|chilli powder|chili powder|chilli flakes|vanilla|nutmeg|clove|allspice|saffron|dill|sage)\b'),
    ('vegetable', r'\b(sweetcorn|corn kernels|sauerkraut|olives?)\b'),
    ('fruit', r'\b(avocado|sultanas?|raisins?)\b'),
    ('bread', r'\bbreadcrumbs?\b'),
    ('herb_spice', r'^(chilli|chili)e?s?$'),
    ('red_meat', r'\b(frankfurters?|wieners?)\b'),
    ('shellfish', r'\b(cuttlefish|brownshrimp|brown shrimps?)\b'),
    ('bread', r'\bbreadsticks?\b'),
    ('sweetener', r'\bchocolate\b'),
    ('nut_seed', r'\b(desiccated|shredded) coconut\b'),
)]


# frying-oil tip: only a label that is itself one of these oils (not 'Crepes fried in sunflower oil'; sesame and coconut are there for taste)
SWAPPABLE_OIL = re.compile(r'^(oil,? (sunflower|vegetable|soy|soya|corn|maize|palm|peanut|groundnut)|(sunflower|vegetable|soy|soya|corn|maize|palm|peanut|groundnut|frying) oil)\b', re.I)
PLAIN_RAPESEED = re.compile(r'^(rapeseed oil|oil, canola|oil, rapeseed(, erucic acid free \(canola\), raw)?)$', re.I)
FRIES = re.compile(r'\b(fry|fried|frying|stir[- ]?fry\w*|deep[- ]?fr\w+)\b', re.I)


REFUSAL = {'bad_position': 'This line is not in the recipe.', 'bad_candidate': 'This food cannot replace this line.',
           'bad_weight': 'Grams must be zero or more, and a line with no weight cannot be scaled.',
           'bad_edit': 'A recipe needs at least one ingredient.', 'no_active_profile': 'This recipe has no nutrition profile for this region.'}
UNSURE = 'Some ingredients of this recipe may be missing or counted twice, so the numbers may be slightly off.'
NOT_YET = "This recipe can't be edited yet: its stored ingredient data has to be recalculated first."


class SimulationError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason

    def detail(self):
        """The answer for the UI: `code` to act on, `message` to show; `reason` keeps the position ('bad_position:7')."""
        code = self.reason.split(':')[0]
        return dict(code=code, message=REFUSAL.get(code, NOT_YET), reason=self.reason)


class NotReady(RuntimeError):
    """The swap foods are still loading after a start; answer 503 with Retry-After, never wait."""

    retry_after = 30

    def detail(self):
        return dict(code='simulate_loading', message='Swap suggestions are still loading. Please try again in a moment.',
                    reason='simulate_loading')


def allowed_roles(role):
    if role is None:
        return set()
    out = {role} | {r for pair in COMPATIBLE if role in pair for r in pair}
    return (out | PROTEIN) if role in PROTEIN else out


def split_lines_bind(saved, recipe_lines):
    """True when every saved line comes from one recipe line and every recipe line is used: a line the profile split in two."""
    from recipe_wrangler.matching.source_context import source_line_key
    words = lambda text: set(re.findall(r'[a-z0-9.]+', source_line_key(text)))
    lines = [words(t) for t in recipe_lines]
    used = set()
    for text in saved:
        own = words(text)
        found = [i for i, w in enumerate(lines) if w == own] or [i for i, w in enumerate(lines) if own and own <= w]
        if len(found) != 1:
            return False
        used.add(found[0])
    return len(used) == len(lines)


# the text check of the engines failed: these may still bind by the positions the graph stores
BINDING_REASONS = {'source_recipe_repeated_lines_require_verification', 'recipe_ingredient_text_does_not_match_profile',
                   'source_recipe_occurrence_alignment_required', 'profile_original_ingredient_text_incomplete'}
# a source line that only names a part of the recipe; "soy sauce" or "salt and pepper" is a food the profile should have
HEADER = re.compile(r'^(for (the )?.*|to (serve|garnish|decorate)|note\b.*|ingredients|sauce|salsa|'
                    r'(.* )?(dressing|vinaigrette|salad|filling|topping|marinade|crumble|base|garnish|stuffing|slaw|coleslaw|glaze|icing|frosting|pastry))$')


# tools and a sub-recipe's title or note are no food line: "Cheese sauce", "Equipment", "frying pan for the mixture", "(see Notes)", "Raspberry sauce (for 4 serves)"
TOOL = re.compile(r'\b(pan|saucepan|opener|spatula|foil|skewers|sticks|bowl|spoon|tray|glasses|straws|board|wrap|container|freezer|processor|cutter|'
                  r'baking dish|baking paper|paper cups|parfait cups|measuring cup)\b', re.I)
GARNISH = re.compile(r'\b(wedges|leaves|slices?|sliced|chopped)\b', re.I)  # a capitalised "Lemon wedges" may be a food
NOT_FOOD_WITH_AMOUNT = re.compile(r'^\*\*|^\[|^[\d.]+ ?cm\b|\b(skewers|cutter|baking dish|paper cups)\b|\((for \d+ serves|makes [^)]*)\)$', re.I)


def _is_header(line):
    plain = line.strip('*_ ')
    if any(ch.isnumeric() for ch in line):
        return bool(NOT_FOOD_WITH_AMOUNT.search(line))
    if re.sub(r'[^a-z ]', '', line.casefold()).strip() == '' or plain.endswith(':') or HEADER.match(re.sub(r'[^a-z ]', '', line.casefold()).strip()):
        return True
    return (line[0] in '(*[' or line.count(')') > line.count('(') or len(line.split()) >= 7 or plain.startswith('Nutrition information')
            or bool(TOOL.search(line)) or plain[:1].isupper() and ',' not in plain and not GARNISH.search(plain))


# words of a scrape fragment ("leaves picked", "rinsed, sliced", "board for chopping"): preparation and tools, never a food
FRAGMENT = re.compile(r"^(?:(?:and|or|the|to|for|of|a|with|then|if|you|need|your|choice|optional|extra|picked|leaves|rinsed|sliced|chopped|diced|"
                      r"drained|peeled|crushed|grated|trimmed|halved|cubed|torn|separate|strands|board|knife|chopping|foil|paper|string|"
                      r"skewers|toothpicks?|bowl|dish|tin|pan|tray)\b[\s,.]*)+$", re.I)


def position_bind(names, saved, edges, source):
    """The source line of every profile line, read at the position the graph stores for its food; raises when a line is in doubt.

    names, saved: the profile's foods and source texts. edges: (position, food) and source: (position, line), both from the graph."""
    from recipe_wrangler.matching.source_context import source_line_key as key
    food = lambda text: {re.sub(r'(ies|es|s)$', '', w) for w in re.findall(r'[^\W\d_]{3,}', text.casefold())}
    amounts = lambda text: set(re.findall(r'\d+(?:\.\d+)?', key(text)))
    # a profile line for each graph edge, in order; "salt and pepper" is one edge and two profile lines (the second one is the twin)
    edge_of, spare = [], list(range(len(edges)))
    for n, name in enumerate(names):
        if spare and edges[spare[0]][1].strip().casefold() == name.strip().casefold():
            edge_of.append(spare.pop(0))
        elif edge_of and name.casefold() in {'salt', 'pepper', 'black pepper'} and name.split()[-1].casefold() in \
                re.findall(r'[a-z]+', edges and key(dict(source).get(edges[edge_of[-1]][0], ''))) and names[n - 1].casefold() in {'salt', 'pepper', 'black pepper'}:
            edge_of.append(edge_of[-1])
        else:
            raise SimulationError('profile_foods_differ_from_recipe')
    if spare:
        raise SimulationError('profile_foods_differ_from_recipe')
    lines = {}
    for position, line in source:
        if key(lines.setdefault(position, line)) != key(line):
            raise SimulationError('source_position_unclear')
    if None in lines or any(position is None for position, _ in edges):
        raise SimulationError('source_position_unclear')
    keys = {p: key(t) for p, t in lines.items()}
    inside = lambda p: [q for q in lines if q != p and keys[q] and keys[q] in keys[p]]
    counted = lambda p: any(ch.isnumeric() for ch in lines[p])
    at = [position for position, _ in edges]  # the source position of each edge, corrected below
    # a section line (the scrape joins a whole section into one line) holds the lines of its foods: read the food at its own line
    for e, (position, name) in enumerate(edges):
        found = [q for q in inside(position) if food(name) <= food(lines[q])] if position in lines and len(inside(position)) >= 2 else []
        if len(found) > 1:  # the section's title may name the food too ("Rocket pesto", "100g rocket")
            found = [q for q in found if counted(q)]
        if len(found) == 1:
            at[e] = found[0]
    # an edge on a title ("Couscous") belongs to the one later line with an amount that names the food and that no other edge uses ("1 cup couscous")
    titled = [e for e, p in enumerate(at) if p in lines and not counted(p) and _is_header(lines[p]) and len(lines[p].split()) < 7]
    taken = {p for e, p in enumerate(at) if e not in titled}
    copied = lambda q: any(p in taken and keys.get(p) == keys[q] for p in (q - 1, q + 1))  # the scrape's doubled copy of a used line
    for e in titled:
        found = {keys[q]: q for q in lines if q > at[e] and q not in taken and not copied(q) and counted(q) and len(inside(q)) < 2 and food(edges[e][1]) <= food(lines[q])}
        if len(found) == 1:
            at[e] = next(iter(found.values()))
            taken.add(at[e])
    # a line the parser split in two ("1 orange 2 quarts water", "cinnamon, cloves") has its second edge numbered past the end of the source:
    # read it at the one line that names the food, or at the one such line no other edge uses
    taken = {p for p in at if p in lines}
    for e, (position, name) in enumerate(edges):
        if position in lines:
            continue
        named = {keys[q]: q for q in lines if food(name) <= food(lines[q]) and len(inside(q)) < 2}
        free = {k: q for k, q in named.items() if q not in taken}
        found = free or named
        if len(found) != 1:
            raise SimulationError('source_position_unclear')
        at[e] = next(iter(found.values()))
        taken.add(at[e])
    bound = [lines[at[e]] for e in edge_of]
    for name, text, line in zip(names, saved, bound, strict=True):
        own = food(name)
        if not own & food(line) or not own <= food(line) and any(own <= food(other) for other in lines.values()):
            raise SimulationError('source_line_names_another_food')
        if amounts(text) - amounts(line):
            raise SimulationError('source_amount_differs_from_profile')
    used = {position for position, _ in edges} | set(at)
    # the scrape doubles a line next to itself (the next or the previous position); fragments and headers hold no food
    ignored = {p for p, line in lines.items() if len(inside(p)) >= 2 or not re.search(r'\d', line) and any(q != p and keys[q].startswith(keys[p]) for q in lines)
               or any(q in used and key(lines[q]) == key(line) for q in (p - 1, p + 1) if q in lines)
               or _is_header(line) or not re.search(r'\d', line) and FRAGMENT.match(line.strip('*_ '))}
    if any(position not in used | ignored for position in lines):
        raise SimulationError('source_line_missing_from_profile')
    # one line written twice in two sections is two uses; the same line at the next position is the scrape's doubled copy, both kept
    where = [at[e] for e in edge_of]
    if any(n.casefold() == names[j].casefold() and key(bound[i]) == key(bound[j]) and abs(where[i] - where[j]) <= 1
           for i, n in enumerate(names) for j in range(i) if where[i] != where[j]):
        raise SimulationError('food_counted_twice')
    return bound


def _names(name, text):
    """Does a saved line name its food? Old profiles hold a few lines of another food ('3 cups vegetable stock' for black pepper)."""
    words = lambda t: {re.sub(r'(ies|es|s)$', '', w) for w in re.findall(r'[^\W\d_]{3,}', t.casefold())}
    return bool(words(name) & words(text))


def _graph_lines(recipe_id):
    from recipe_wrangler.utils.neo4j_utils import run_query
    row = run_query('''MATCH (r:Recipe {recipe_id: $id})
        RETURN [(r)-[h:HAS_INGREDIENT]->(i) | [h.position, i.name]] AS edges,
               [(r)-[h:HAS_INGREDIENT_ORIGINAL]->(o) | [h.position, coalesce(o.original_text, o.name, '')]] AS source''', {'id': recipe_id})[0]
    return [sorted(row[k], key=lambda x: (x[0] is None, x[0] or 0)) for k in ('edges', 'source')]


def _load(recipe_id, region):
    from recipe_wrangler.repositories import matching_store as store
    from recipe_wrangler.tools import fetch_recipe_info as fetch

    from .comparison_store import ComparisonLoadError, load_active_snapshot
    from .enhancement_pipeline import _verify_source_binding
    from .service import _region_to_source
    source = _region_to_source(region)
    try:
        before = store.active_profile(recipe_id, source, include_provenance=True)
        if not before:
            raise ComparisonLoadError('no_active_profile')
        snapshot = load_active_snapshot(recipe_id, source, allow_input_estimates=True)
        if snapshot.run_id != before['run_id']:
            raise ComparisonLoadError('snapshot_run_differs')
        recipe = fetch.fetch_recipe_info_by_id(recipe_id)
        bound, unsure = [''] * len(snapshot.ingredients), None
        try:
            _verify_source_binding(snapshot, recipe, before['profile'])
        except ComparisonLoadError as error:
            saved = [i.original_text or (i.source_evidence.source_line if i.source_evidence else '') for i in snapshot.ingredients]
            if error.reason not in BINDING_REASONS:
                raise
            if error.reason != 'source_recipe_occurrence_alignment_required' or not split_lines_bind(saved, recipe['original_ingredients']):
                names = [i.name or '' for i in snapshot.ingredients]
                try:
                    bound = position_bind(names, saved, *_graph_lines(recipe_id))
                except SimulationError as doubt:  # the lines do not match up: use the foods and grams the recipe page already shows, with a note
                    unsure = doubt.reason
                    bound = [text if _names(name, text) else name for name, text in zip(names, saved)]
    except ComparisonLoadError as error:
        raise SimulationError(error.reason) from error
    ns, error = na.make_evaluator(snapshot, before['profile'])
    if ns is None:
        raise SimulationError(error)
    lines = {}
    for i, source_line in zip(snapshot.ingredients, bound, strict=True):
        weight = i.quantity.weight_g or 0
        label = (i.composition.provenance.get('candidate') or {}).get('document', '') if i.composition else ''
        candidate_id = (i.composition.provenance.get('candidate_id') or '') if i.composition else ''
        cf = sl.item_factor_for(i.name or i.original_text or '', weight, source, label, candidate_id)[0]
        lines[i.position] = dict(position=i.position, text=(source_line if unsure else i.original_text or source_line) or i.name or '', name=i.name or '', label=label, weight_g=weight,
                                 cf=cf, role=line_role(i.name or '', label))
    return dict(source=source, region=region.upper(), unsure=unsure, title=recipe.get('title') or recipe_id, serves=snapshot.serves or 1,
                release_id=snapshot.release_id, evaluate=ns['evaluate'], lines=lines, ns=ns,
                frying=bool(FRIES.search(' '.join(recipe.get('instructions') or []))),
                steps=flat_steps(recipe.get('instructions')), duration=_minutes(recipe.get('duration')))


def _minutes(value):
    try:
        return float(value) or None
    except (TypeError, ValueError):
        return None


def can_swap(line):
    return line['role'] is not None and line['role'] not in NEVER_TARGET


# black or white pepper is a spice; food_roles reads every 'pepper' as a vegetable (bare 'pepper' in a recipe line is the spice)
PEPPER_SPICE = re.compile(r'^\s*pepper\s*$|\bpeppercorns?\b|\b(black|white|cracked)\s+pepper\b|\bpepper,\s*(black|white)\b', re.I)


def food_role(label):
    """'Mince Chicken Raw' is poultry: the shared rules read the first word, 'mince', as red meat. Plain 'Mince' stays red meat."""
    if PEPPER_SPICE.search(label or ''):
        return 'herb_spice'
    return role_of(re.sub(r'\bminced?\b', '', label or '', flags=re.I)) or role_of(label)


def line_role(name, label):
    """Role of a recipe line: salt is always a seasoning ('pepper and salt' is not a pepper), then food_roles, then LINE_ROLES."""
    if SALT.search(name):
        return 'herb_spice'
    if re.search(r'\boats\b', name, re.I):  # food_roles reads 'Porridge oats' as a ready dish
        return 'rice_grain'
    return food_role(name) or food_role(label) or next((role for role, rx in LINE_ROLES if rx.search(name) or rx.search(label)), None)


NOT_SHOWN = re.compile(r'raw|uncooked|unspecified|prepacked|average|retail', re.I)


def display(label):
    """'CHEESE, CHEDDAR TYPE, 34% FAT' -> 'Cheese, cheddar type, 34% fat': only words that say nothing to a cook ('raw', 'unspecified',
    notes in brackets) go; fat levels and cuts stay."""
    parts = [re.sub(r'(?<!\bfrom)\s+raw$', '', p.strip(), flags=re.I) for p in re.sub(r'\([^)]*\)', '', label).split(',')]
    name = ', '.join(p for p in parts if p and not NOT_SHOWN.fullmatch(p)).lower() or label.lower()
    return _capital(name)


def _filled(r, role):
    """Per-100 g values with the reviewed fills and two safe rules, or None while sugar, saturated fat or sodium is still unknown."""
    v = dict(r.get('v') or {})
    for k, fill in RECORD_FILLS.get(r['candidate_id'], {}).items():
        if v.get(k) is None:
            v[k] = fill['value']
    if v.get('sugar_g') is None and role in PLAIN_ANIMAL and not PROCESSED_MEAT.search(r['label']):
        v['sugar_g'] = 0.0  # plain meat and fish carry no sugar (the matcher's rule:no_sugar_in_raw_meat_or_fish)
    if v.get('saturated_fat_g') is None and v.get('fat_g') is not None and v['fat_g'] <= 0.5:
        v['saturated_fat_g'] = v['fat_g']  # the matcher's rule:saturated_fat_at_most_fat_0.5g
    return v if all(v.get(k) is not None for k in REQUIRED) else None


def is_fvl(food):
    """Fruit/vegetable/legume/nut share of a swapped-in food. A record label fools the name regex ('Chicken, corn-fed'), so the role decides first."""
    if food['role'] in NOT_FVL:
        return False
    if food['role'] == 'oil':
        return bool(APPROVED_OIL.search(food['label']))
    return is_fruit_vegetable_legume_or_nut({'name': food['label']})


def _worst_for_health(ctx):
    """(position, reason): the line that supplies most of the negative Nutri-Score item carrying the most points, or (None, None)."""
    ns = ctx['ns']
    items = na.score(ns['base'], ns['mass'], ns['context'].fruit_veg_legume_percent, ns['context'].food_type)['negative_points']['items']
    item = max(NEGATIVE, key=lambda k: items[k]['points'])  # max keeps the first of equal values, so NEGATIVE's order breaks ties
    if not items[item]['points']:
        return None, None
    key, words = NEGATIVE[item]
    swappable = [p for p in ns['details'] if can_swap(ctx['lines'][p])]  # water, sauces, doughs, baking powder: nothing to swap them for
    if not swappable:
        return None, None
    position = max(swappable, key=lambda p: ns['details'][p].get(key) or 0)
    return position, f'biggest source of {words}'


@lru_cache(maxsize=8)
def targets(release_id, source):
    """{candidate_id: record} of the foods a user may swap in, one per label (the regional table's record first)."""
    pool = sa._pool(na.release_records(release_id), source, sl.label_factor_for)
    pool.sort(key=lambda r: (r['collection'] == 'nutritional_ingredients_eu', r['candidate_id']))  # the database gives no fixed order
    out, seen = {}, set()
    for r in pool:
        label = r['label']
        role = food_role(label)
        key = tuple(re.findall(r'[a-z0-9]+', label.lower()))  # 'Cheese Cheddar' and 'Cheese, Cheddar' are one choice
        if role is None or role in NEVER_TARGET or is_compound(label) or VAGUE_TARGET.search(label) or SAUCE.search(label) or NOT_OFFERED.search(label) \
                or DISH.search(label) \
                or key in seen:
            continue
        v = _filled(r, role)
        if v is None:
            continue
        seen.add(key)
        out[r['candidate_id']] = dict(candidate_id=r['candidate_id'], label=label, name=display(label), role=role, values=v, cf=r['cf'],
                                      dry_pulse=role == 'legume' and bool(DRY_PULSE.search(label)),
                                      offal=role in PLAIN_ANIMAL and bool(OFFAL_SOURCE.search(label)))
    names = Counter(f['name'] for f in out.values())
    for f in out.values():
        if names[f['name']] > 1:  # 'Barley' and 'Barley, uncooked' are different foods: show the whole label
            f['name'] = _capital(f['label'].lower())
    return out


def _main(ctx):
    title = content_words(ctx['title'])
    mains = [l for l in ctx['lines'].values() if l['role'] in MAIN_ROLES and l['weight_g'] > 0]
    named = [l for l in mains if content_words(l['name'] or l['label']) & title]
    best = max(named or mains, key=lambda l: l['weight_g'], default=None)
    return best and best['position']


def _co2(lines, serves):
    """kg CO2e per serving by the sustainability engine's rule: the lines with a factor, once they hold MIN_SCORED_SHARE of the mass."""
    lines = list(lines)
    mass = sum(l['weight_g'] for l in lines) or 1
    scored = [l for l in lines if l['cf'] is not None]
    if sum(l['weight_g'] for l in scored) / mass < sa.MIN_SCORED_SHARE:
        return None
    return sum(l['weight_g'] * l['cf'] for l in scored) / 1000 / serves


COST_MESSAGE = {'cheaper': 'You used a cheaper ingredient, so the recipe costs less.', 'less': 'This change makes the recipe cheaper.', 'same': 'The recipe costs about the same.',
                'dearer': 'This change makes the recipe more expensive.'}


def _cost(lines, serves, region):
    """(EUR per serving of the priced lines, positions without a price)."""
    from recipe_wrangler.pricing.cost_calculator import calculate_recipe_cost_profile
    from recipe_wrangler.pricing.recipe_cost_categories import load_recipe_cost_calibration
    lines = [l for l in lines if l['weight_g'] > 0]
    priced = [dict(name=l['price_name'], weight_g=l['weight_g'], position=n) for n, l in enumerate(lines)]
    profile = calculate_recipe_cost_profile(priced, serves, region, calibration=load_recipe_cost_calibration(region))
    missing = {l['position'] for l, i in zip(lines, profile['ingredients']) if i['cost_status'] != 'costed'}
    return profile['matched_cost_lower_bound_per_serving_eur'], missing


def _cost_change(lines, after, positions, serves, region):
    """Price verdict on the edited lines only (unchanged lines cancel out), never a number; None when an edited line has no price.
    Same thresholds as the swap price check: cheaper from EUR 0.05 per serving less, dearer above EUR 0.10 more."""
    from .fallback import MAX_EXTRA_PER_SERVING_EUR, MIN_SAVING_PER_SERVING_EUR, SEASONING, _same_food
    # seasonings cannot move the price; a healthier version of the same food (wholemeal pasta) costs about the same
    priced = [p for p in positions if not SEASONING.search(lines[p]['name'] or lines[p]['label'] or '')
              and not (after[p]['label'] != lines[p]['label'] and _same_food(lines[p]['name'] or '', after[p]['label'] or ''))]
    if not priced:
        return dict(change='same', message=COST_MESSAGE['same'])
    old, old_missing = _cost([dict(lines[p], price_name=lines[p]['name'] or lines[p]['label']) for p in priced], serves, region)
    new, new_missing = _cost([after[p] for p in priced], serves, region)
    if old_missing or new_missing:
        return None
    difference = (new or 0) - (old or 0)
    change = 'cheaper' if difference <= -MIN_SAVING_PER_SERVING_EUR else 'dearer' if difference > MAX_EXTRA_PER_SERVING_EUR else 'same'
    swapped = all(after[p]['label'] != lines[p]['label'] for p in priced)  # fewer grams or a removed line is no cheaper ingredient
    return dict(change=change, message=COST_MESSAGE['less' if change == 'cheaper' and not swapped else change])


def _capital(text):
    return text[:1].upper() + text[1:]


def _rounded(values):
    """For the answer only: sodium in whole mg, the rest to 0.1. The calculation keeps full precision.
    A value that is not a finite number answers null: round(inf) raised OverflowError and the request answered 500 (RW-5)."""
    def one(k, v):
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        return round(v) if k == 'sodium_mg' else round(v, 1)
    return {k: one(k, v) for k, v in (values or {}).items()}


def _summary(result, side, co2):
    return dict(nutri_score=result[f'grade_{side}'], score=result[f'score_{side}'], per_serving=_rounded(result[f'{side}_per_serving']),
                co2e_kg_per_serving=None if co2 is None else round(co2, 4))


def oil_tip(line, saturated_fat_g, foods):
    """Rapeseed oil for another frying oil with more saturated fat, or None. `saturated_fat_g` is what the line supplies now."""
    if line['role'] != 'oil' or not line['weight_g'] or not SWAPPABLE_OIL.search(line['label']):
        return None
    best = min((f for f in foods.values() if PLAIN_RAPESEED.search(f['label'])), key=lambda f: f['values']['saturated_fat_g'], default=None)
    if best is None or best['values']['saturated_fat_g'] >= saturated_fat_g * 100 / line['weight_g']:
        return None
    return dict(candidate_id=best['candidate_id'], name=best['name'], message='For frying, rapeseed oil has less saturated fat than this oil.')


def options(recipe_id, region):
    """The recipe's lines with flags, plus the baseline numbers. `foods` lists what a line may become."""
    ctx = _load(recipe_id, region)
    evaluate, lines = ctx['evaluate'], ctx['lines']
    base = evaluate({}, {})
    worst_health, health_reason = _worst_for_health(ctx)
    worst_co2 = max((p for p, l in lines.items() if l['cf'] is not None), key=lambda p: lines[p]['weight_g'] * lines[p]['cf'], default=None)
    main = _main(ctx)
    swaps = targets(ctx['release_id'], ctx['source']) if ctx['frying'] else {}
    shared = Counter(l['text'] for l in lines.values())  # 'Salt and pepper' is one source text for two foods
    items = []
    for p, l in lines.items():
        items.append(dict(position=p, text=l['text'], food=_capital(l['name'] or display(l['label'])),
                          shared_text=shared[l['text']] > 1, weight_g=round(l['weight_g'], 1), role=l['role'], swappable=can_swap(l),
                          is_main=p == main, worst_for_health=p == worst_health, worst_for_environment=p == worst_co2,
                          health_reason=health_reason if p == worst_health else None,
                          suggestion=oil_tip(l, ctx['ns']['details'].get(p, {}).get('saturated_fat_g') or 0, swaps)))
    items.sort(key=lambda i: (not i['is_main'], i['role'] in LAST, not (i['worst_for_health'] or i['worst_for_environment']), i['position']))
    return dict(recipe_id=recipe_id, region=ctx['region'], title=ctx['title'], serves=ctx['serves'], ingredients=items,
                note=dict(code=ctx['unsure'], message=UNSURE) if ctx.get('unsure') else None,
                baseline=_summary(base, 'before', _co2(lines.values(), ctx['serves'])))


def fits(line, food):
    """Role rule; dried pulses only for a dried-pulse line (300 g dried chickpeas is not 300 g of prawns); offal only for an offal line."""
    dry_line = line['role'] == 'legume' and bool(DRY_PULSE.search(line['label'] or line['name']))
    offal_line = bool(OFFAL_SOURCE.search(line['label'] or line['name']))
    return food['role'] in allowed_roles(line['role']) and (not food['dry_pulse'] or dry_line) and (not food.get('offal') or offal_line)


# ponytail: one recipe load per 5-minute window for the food search, which runs on every keystroke (a load is ~95 ms, the search ~1 ms).
# A profile re-run inside the window can only make the list slightly stale; POST /simulate always loads fresh and re-checks the food.
@lru_cache(maxsize=256)
def _recent_load(recipe_id, region, window):
    return _load(recipe_id, region)


def stored_swaps(recipe_id, region):
    """[(source_line, candidate_id, labels, why)] our engines found for this recipe and region: the stored adaptation first, then the
    stored candidates that qualified."""
    from recipe_wrangler.repositories.recipe_adaptations import get_adaptation, get_candidates
    region = region.upper()
    found = []

    def add(c, why):
        if c.get('operation', 'SWAP_FOOD') == 'SWAP_FOOD' and c.get('source_line'):
            labels = [c[k] for k in ('record_label', 'to_label', 'candidate_label') if c.get(k)]
            found.append((c['source_line'], c.get('candidate_id'), labels, why))

    for mode, why in (('nutrition', 'healthier'), ('sustainability', 'greener'), ('combined', 'healthier')):
        row = get_adaptation(recipe_id, mode, region)
        if row and row['status'] == 'adapted' and row['swap']:
            for c in row['swap'] if isinstance(row['swap'], list) else [row['swap']]:
                add(c, 'greener' if c.get('category') == 'co2_swap' else why)
    data = get_candidates(recipe_id, region) or {}
    for c in data.get('nutrition') or []:
        if c.get('status') == 'qualifies':
            for part in c.get('changes') or [c]:
                add(part, 'healthier')
    for c in (data.get('green') or {}).get('candidates') or []:
        add(c, 'greener')
    return found


def picks(line, swaps, foods):
    """{candidate_id: (rank, why)} of our stored swaps for this line, one per kind of food (first word: not five chickens in a row; the
    rest stay in the normal order). Lines are matched by their text: a position moves on a re-run."""
    by_label = {f['label'].lower(): cid for cid, f in foods.items()}
    out, kinds = {}, set()
    for text, cid, labels, why in swaps:
        if text != line['text']:
            continue
        cid = cid if cid in foods else next((by_label[l.lower()] for l in labels if l.lower() in by_label), None)
        kind = cid and re.findall(r'[a-z]+', foods[cid]['label'].lower())[:1]
        if cid and str(kind) not in kinds:
            kinds.add(str(kind))
            out[cid] = (len(out), why)
    return out


_USAGE_LOCK = threading.Lock()  # one count at a time
_USAGE_STATE_LOCK = threading.Lock()
_USAGE: dict = {}  # release_id -> {candidate_id: recipes using it}; a few releases at most
_USAGE_LOADERS: dict = {}  # release_id -> the background thread counting it
_USAGE_FAILED_AT: dict = {}  # release_id -> monotonic time of the last failed count
USAGE_RETRY_SECONDS = 60  # after a failed count, a request starts another no sooner than this


def usage(release_id):
    """{candidate_id: number of recipes using it}. Never waits: the count reads every stored profile run (minutes on a cold
    production cache), and a request used to wait on it holding a worker until the gateway gave up (RW-6). Until it is loaded
    this starts it in the background (once) and raises NotReady, which the route answers with 503 + Retry-After."""
    counts = _USAGE.get(release_id)
    if counts is not None:
        return counts
    _start_usage_load(release_id)
    raise NotReady('simulate_loading')


def usage_ready(release_id) -> bool:
    return release_id in _USAGE


def load_usage(release_id):
    """Count now and keep the result (blocking; the startup warmup and the background loader)."""
    with _USAGE_LOCK:
        counts = _USAGE.get(release_id)
        if counts is None:
            counts = _count_usage(release_id)
            while len(_USAGE) >= 4:
                _USAGE.pop(next(iter(_USAGE)))
            _USAGE[release_id] = counts
        return counts


def _background_usage(release_id):
    try:
        load_usage(release_id)
    except Exception:
        _USAGE_FAILED_AT[release_id] = time.monotonic()
        logger.warning('simulate: counting food usage failed; a later request retries', exc_info=True)


def _start_usage_load(release_id):
    with _USAGE_STATE_LOCK:
        loader = _USAGE_LOADERS.get(release_id)
        if loader is not None and loader.is_alive():
            return
        failed = _USAGE_FAILED_AT.get(release_id)
        if failed is not None and time.monotonic() - failed < USAGE_RETRY_SECONDS:
            return
        loader = threading.Thread(target=_background_usage, args=(release_id,), name='simulate-usage', daemon=True)
        _USAGE_LOADERS[release_id] = loader
        loader.start()


def _usage_timeout_ms() -> int:
    """The count's own statement timeout: long (it is minutes on a cold cache) but not unbounded."""
    try:
        return max(1000, int(float(os.getenv('RW_USAGE_COUNT_TIMEOUT_S', '900')) * 1000))
    except ValueError:
        return 900_000


def _count_usage(release_id):
    from sqlalchemy import text

    from recipe_wrangler.utils.nutrition_postgres import get_engine
    with get_engine().begin() as conn:
        conn.execute(text(f"SET LOCAL statement_timeout = {_usage_timeout_ms()}"))
        rows = conn.execute(text(
            "SELECT d->>'selected_candidate_id', count(DISTINCT a.recipe_id) FROM matching_active_profiles a "
            "JOIN matching_profile_runs r USING (run_id), jsonb_array_elements(r.profile->'details') d GROUP BY 1"))
        return dict(rows.all())


# same 5-minute window as the recipe load: a keystroke must not read the stored suggestions again
@lru_cache(maxsize=256)
def _recent_swaps(recipe_id, region, window):
    return stored_swaps(recipe_id, region)


def warm():
    """Load the active release's swap foods for every region, so the first /simulate user does not wait (~9 s)."""
    from recipe_wrangler.repositories.matching_store import deployment
    from .service import _region_to_source
    release_id = deployment()['release_id']
    for region in ('IE', 'HU', 'SI', 'EU'):
        targets(release_id, _region_to_source(region))
    load_usage(release_id)


def _breaks_user(food, allergens, diet):
    return bool((allergens or diet) and na.user_restriction_problems([na.one_food(food['label'])], allergens, diet))


def foods(recipe_id, region, position, q='', limit=30, allergens=(), diet=None):
    """Foods the line at `position` may become: every word of `q` in the name. First our own stored swaps for this line (`suggested`:
    healthier or greener), then the line's own role, then the foods most recipes use. Foods with the user's allergens or outside their diet are left out."""
    window = int(time.time() // 300)
    ctx = _recent_load(recipe_id, region, window)
    line = ctx['lines'].get(position)
    if line is None:
        raise SimulationError(f'bad_position:{position}')
    words = q.lower().split()
    pool = targets(ctx['release_id'], ctx['source'])
    hits = [f for f in pool.values() if fits(line, f) and f['label'].lower() != line['label'].lower() and all(w in f['label'].lower() for w in words)]
    ours, used = picks(line, _recent_swaps(recipe_id, region, window), pool), usage(ctx['release_id'])
    last = (len(pool), None)
    starts = [re.compile(r'\b' + re.escape(w)) for w in words]  # 'sal' lists salmon before 'unsalted'
    hits.sort(key=lambda f: (not all(s.search(f['label'].lower()) for s in starts), ours.get(f['candidate_id'], last)[0], f['role'] != line['role'], -used.get(f['candidate_id'], 0),
                             len(f['label']), f['label'].lower()))
    out = []
    for f in hits:  # the restriction check is lexical and cached per label, so it runs only until the page is full
        if len(out) == limit:
            break
        if not _breaks_user(f, allergens, diet):
            out.append(dict(candidate_id=f['candidate_id'], name=f['name'], role=f['role'], suggested=ours.get(f['candidate_id'], last)[1]))
    return dict(position=position, role=line['role'], foods=out)


def _apply(ctx, edits):
    """edits: [{position, op: 'swap'|'grams'|'remove', candidate_id?, weight_g?}] -> (changes for the evaluator, lines after the edits)."""
    lines, foods = ctx['lines'], targets(ctx['release_id'], ctx['source'])
    changes, adds, after = {}, [], {p: dict(l, price_name=l['name'] or l['label']) for p, l in lines.items()}
    for e in edits:
        p = e['position']
        if p not in lines or p in changes:
            raise SimulationError(f'bad_position:{p}')
        old = lines[p]
        weight = 0 if e['op'] == 'remove' else old['weight_g'] if e.get('weight_g') is None else e['weight_g']
        if weight < 0 or e['op'] == 'grams' and (e.get('weight_g') is None or not old['weight_g']):  # a 0 g line has nothing to scale
            raise SimulationError(f'bad_weight:{p}')
        if e['op'] == 'swap':
            f = foods.get(e.get('candidate_id'))
            if f is None or not fits(old, f):
                raise SimulationError(f'bad_candidate:{p}')
            # the old line leaves and the new food is added, so the fruit/vegetable share follows the new food
            changes[p] = [(0, None)] if old['weight_g'] else []
            adds.append((weight, f['values'], is_fvl(f)))
            after[p] = dict(old, weight_g=weight, cf=f['cf'], label=f['label'], name=f['name'], price_name=sl.cook_label(f['label'], old['text']))
        else:
            changes[p] = [(weight, None)] if old['weight_g'] else []
            after[p] = dict(after[p], weight_g=weight)
    if sum(l['weight_g'] for l in after.values()) <= 0:
        raise SimulationError('bad_edit:empty_recipe')
    if adds:
        changes['add'] = adds
    return changes, after


def simulate(recipe_id, region, edits, allergens=(), diet=None):
    """Before and after the user's edits, side by side, plus warnings: allergens the swapped-in foods add to the recipe, and the user's own
    allergen or diet problems. A warning never blocks: the user chose the edit."""
    ctx = _load(recipe_id, region)
    lines = ctx['lines']
    changes, after = _apply(ctx, edits)
    result = ctx['evaluate'](changes, {})
    region_code, serves = ctx['region'], ctx['serves']
    edited = [p for p in changes if p != 'add']
    new = [na.one_food(after[p]['label']) for p in edited if after[p]['label'] != lines[p]['label']]
    kept = [l['text'] for p, l in after.items() if l['weight_g'] > 0 and l['label'] == lines[p]['label']]
    added = sorted(na._allergens_in(tuple(new)) - na._allergens_in(tuple(kept))) if new else []
    return dict(recipe_id=recipe_id, region=region_code, title=ctx['title'], serves=serves, edits=edits,
                allergens_added=added, user_restriction_problems=na.user_restriction_problems(new, allergens, diet) if new else [],
                cost=_cost_change(lines, after, edited, serves, region_code) if edited else None,
                before=_summary(result, 'before', _co2(lines.values(), serves)),
                after=_summary(result, 'after', _co2(after.values(), serves)))


GRAMS_FIRST = re.compile(r'^\s*\d+(?:\.\d+)?\s*g\b', re.I)


def _edited_text(old, new):
    """The recipe line after an edit, written by code: '200g turkey' at 150 g -> '150g turkey'; a swap names the new food."""
    grams = f"{round(new['weight_g'], 1):g}g"
    if new['label'] != old['label']:
        return f"{grams} {display(new['label']).lower()}"
    return GRAMS_FIRST.sub(grams, old['text']) if GRAMS_FIRST.match(old['text']) else f"{grams} {old['name'] or old['text']}"


# Live rewrite of the steps for "Show full recipe": hosted OpenRouter only (never a local model), on when ADAPT_LLM_SOURCE=openrouter.
# No spend cap here, as for the live swap review: the limit is set on the OpenRouter key.
_STEP_CACHE: dict = {}  # same recipe and edits: a good rewrite is paid once per process


class StepsOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    instructions: list[llm.StepOut] = Field(min_length=1)


STEPS_SYSTEM = (
    'You are a careful recipe editor. The cook swapped or removed some ingredients (`changes`). You get only the steps that name them. '
    'Return JSON in the response_schema format: exactly one output step per input step, in order, with source_steps equal to [n].\n'
    'Swapped food: put its new name where the old one was, written as a cook would say it ("the chicken", "the chick peas"; "Beans, edamame, frozen, boiled in unsalted water" is "the edamame beans").\n'
    'Removed food: delete it together with its own amount and the words that only serve it. Never write another food in its place. Keep the other foods, with their words.\n'
    'Copy everything else word for word: no other rewording, no new quantity, time or temperature, no step number inside the text.\n'
    'Examples, salt removed:\n'
    '"Boil the pasta in water with a pinch of salt for 10 minutes." -> "Boil the pasta in water for 10 minutes."\n'
    '"Season with a little salt and plenty of cracked black pepper." -> "Season with plenty of cracked black pepper."\n'
    '"Place the couscous in a bowl and add a pinch of salt." -> "Place the couscous in a bowl."\n'
    '"Grate the cucumber, sprinkle it with salt and let it sit." -> "Grate the cucumber and let it sit."\n'
    'Example, black beans swapped for chick peas:\n'
    '"Mash the onion with the black beans." -> "Mash the onion with the chick peas."\n'
    'Return JSON only.')


def _model():
    if os.getenv('ADAPT_LLM_SOURCE', '').strip().lower() != 'openrouter':
        return None
    client = _Hosted()
    client.case = '/simulate steps'  # names the call in the token log
    return client


def _mentions(word, texts):
    return bool(word) and any(re.search(rf'\b{re.escape(word)}s?\b', t, re.I) for t in texts)


HARMFUL_LOSS = {'when', 'once', 'not', 'no', 'never', 'without', 'until', 'before', 'after'}
GLUE = {'with', 'in', 'on', 'into', 'then', 'for'}  # small words a sentence may need once a food has left it
MAX_LOST = 4


def _harmful_edits(old, new, changes, kept_names):
    """Edits of one step that would mislead the cook: a word that comes from neither the step nor the new food's line, or the loss of a
    number, another food, a 'not' or 'until', or more than a few words. Losing 'cracked' next to a removed salt is no reason to show the old steps."""
    def stems(*texts):
        return {llm.stem(w) for t in texts if t for w in llm.words(t)}
    a, b = llm.words(old), llm.words(new)
    come = stems(*(t for c in changes for t in c[2:]))
    go = stems(*(c[1] for c in changes)) | stems(*(c[0] for c in changes)) - stems(*kept_names)
    kept_foods = {llm.stem(llm.food_word(n)) for n in kept_names}
    added, lost, harmful = [], [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        added += [w for w in b[j1:j2] if w not in llm.STOP | GLUE and llm.stem(w) not in come]
        for w in a[i1:i2]:
            if w[0].isdigit() or w in HARMFUL_LOSS or llm.stem(w) not in go and (llm.stem(w) in kept_foods or role_of(w)):
                harmful.append(w)
            elif w not in llm.STOP | GLUE and llm.stem(w) not in go:
                lost.append(w)
    return added, harmful + (lost if len(lost) > MAX_LOST else [])


def _steps_problems(out, steps, changes, kept_names):
    """Code checks on the model's steps: structure, no harmful edit, no invented quantity, no removed or
    swapped-out food left, the new food named where the old one was."""
    if [s.source_steps for s in out.instructions] != [[i] for i in range(1, len(steps) + 1)]:
        return ['write exactly one output step per input step, in order, with source_steps equal to [n]']
    new_steps = [llm.STEP_NUMBER.sub('', s.text) for s in out.instructions]
    problems = []
    for i, (old, new) in enumerate(zip(steps, new_steps), 1):
        added, lost = _harmful_edits(old, new, changes, kept_names)
        if added:
            problems.append(f'step {i}: do not write "{", ".join(dict.fromkeys(added))}" there; leave the removed food out and put nothing in its place')
        if lost:
            problems.append(f'step {i}: keep "{", ".join(dict.fromkeys(lost))}" from the original step')
    invented = llm.quantities(' '.join(new_steps)) - llm.quantities(' '.join(steps)) - llm.quantities(' '.join(c[2] or '' for c in changes))
    if invented:
        problems.append('invented quantities: ' + ', '.join(f'{n} {u}' for n, u in sorted(invented)))
    for old_text, old_name, new_text, new_name in changes:
        old_word = llm.food_word(old_name)
        if _mentions(old_word, new_steps) and not _mentions(old_word, kept_names + [new_name or '']):
            problems.append(f'"{old_word}" is still mentioned' + ('' if new_name else ' but was removed from the recipe'))
        if new_name and _mentions(old_word, steps) and not _mentions(llm.food_word(new_name), new_steps):
            problems.append(f'name the new food "{llm.food_word(new_name)}" where the steps used "{old_word}"')
        if new_name and ',' in new_name and any(new_name.casefold() in n.casefold() for n in new_steps):
            problems.append(f'write "{new_name}" as a cook would say it, not as a database name')
    return problems


ASCII_FRACTION = re.compile(r'(?<![\d/])(1/2|1/4|3/4|1/3|2/3)(?![\d/])')


def _signs(text):
    return ASCII_FRACTION.sub(lambda m: dict(zip(('1/2', '1/4', '3/4', '1/3', '2/3'), '½¼¾⅓⅔'))[m[0]], text)


def _new_amount(original, text, name, grams, others):
    """The step with a line's new amount, written by code: only where the old amount stands next to the food's name, and no other line
    (`others`: text and name) fits that place better, or as well with the same amount. An amount alone ('1 tbsp water' beside '1 tbsp oil') is left as it is."""
    def amounts(t):
        return {q for q in llm.quantities(_signs(t)) if q[1] not in ('deg', 'min', 'h')}
    def named(name, near):
        return len({llm.stem(w) for w in llm.words(name) if w not in llm.STOP} & near)
    if re.search(r'\bplus\b', text, re.I) and len(amounts(text)) > 1:
        return original  # '1 tbsp oil, plus 2 tsp': the new grams are the sum of both
    step = _signs(original)
    old, found = amounts(text), list(llm.QUANTITY.finditer(step))
    changed = False
    for i, m in reversed(list(enumerate(found))):
        if not amounts(m[0]) & old or step[:m.start()].endswith('/'):
            continue
        ahead = step[m.end():found[i + 1].start() if i + 1 < len(found) else None]
        behind = step[found[i - 1].end() if i else 0:m.start()] if step[:m.start()].endswith('(') else ''
        near = {llm.stem(w) for w in llm.words(behind)[-2:] or llm.words(re.split(r'[.,;)]|\b(?:and|with)\b', ahead)[0])[:5]}
        mine = named(name, near)
        if mine and not any(named(n, near) > mine or named(n, near) == mine and amounts(t) & amounts(m[0]) for t, n in others):
            step, changed = step[:m.start()] + grams + step[m.end():], True
    return step if changed else original


def _rewritten_steps(title, new_title, original, changes, kept_names, before, after, amounts=()):
    """(steps, rewritten, reason). Code writes the new amounts (`amounts`: arguments of _new_amount); the model runs only when a swapped
    or removed food appears in the steps."""
    steps = original
    for amount in amounts:
        steps = [_new_amount(step, *amount) for step in steps]
    changes = [c for c in changes if c[2] is None or c[3]]
    touched = [i for i, step in enumerate(steps) if any(_mentions(llm.food_word(c[1]), [step]) for c in changes)]
    if not touched:
        return (steps, True, None) if steps != original else (original, False, 'no_change_needed')
    key = json.dumps([title, steps, changes, kept_names])
    if key in _STEP_CACHE:
        return _STEP_CACHE[key]
    model = _model()
    if model is None:
        return original, False, 'model_off'
    todo = [steps[i] for i in touched]  # the model sees only the steps to edit; code keeps the others as they are
    user = {'title_before': title, 'title_after': new_title, 'ingredients_before': before, 'ingredients_after': after,
            'changes': [{'before': c[0], 'after': c[2] or 'removed'} for c in changes],
            'steps': [f'{i}. {s}' for i, s in enumerate(todo, 1)], 'response_schema': StepsOut.model_json_schema()}
    messages = [{'role': 'system', 'content': STEPS_SYSTEM}, {'role': 'user', 'content': json.dumps(user, ensure_ascii=False)}]
    try:
        out, problems = llm._call(model, messages, StepsOut, lambda o: _steps_problems(o, todo, changes, kept_names), [])
    except Exception:  # timeout, provider error, spent key: the card keeps the original steps
        logging.getLogger(__name__).warning('simulate step rewrite failed', exc_info=True)
        return original, False, 'model_unavailable'
    if out is None:  # not cached: one bad answer must not fix the card to the old steps until a restart
        return original, False, 'rewrite_rejected'
    new = dict(zip(touched, (llm.STEP_NUMBER.sub('', s.text) for s in out.instructions)))
    result = [new.get(i, step) for i, step in enumerate(steps)], True, None
    if len(_STEP_CACHE) > 1000:
        _STEP_CACHE.clear()
    _STEP_CACHE[key] = result
    return result


def full_recipe(recipe_id, region, edits):
    """The recipe card after the user's edits: new title when the main meat or fish changes (code), edited lines (code; removed ones left
    out, `changed_lines` indexes the rest), the steps rewritten live by the model when they name a changed food (`steps_rewritten`;
    otherwise the original steps and `steps_reason`) and the recipe's stated time in minutes."""
    ctx = _load(recipe_id, region)
    lines = ctx['lines']
    _, after = _apply(ctx, edits)
    edited = {e['position'] for e in edits}
    ingredients, changed, swaps = [], [], []
    for p in sorted(after):
        old, new = lines[p], after[p]
        if p in edited and not new['weight_g'] and old['weight_g']:
            continue  # removed
        partner_edited = any(q in edited for q, l in lines.items() if q != p and l['text'] == old['text'])  # 'Salt and pepper': one line, two foods
        if p not in edited and not partner_edited and old['text'] in ingredients:
            continue
        if p in edited:
            changed.append(len(ingredients))
            if new['label'] != old['label']:
                swaps.append(dict(source_line=old['text'], matched_label=old['label'], candidate_label=new['label'],
                                  category='protein_swap' if old['role'] in MAIN_ROLES and food_role(new['label']) in MAIN_ROLES else None))
        ingredients.append(_edited_text(old, new) if p in edited else _capital(old['name'] or old['text']) if partner_edited else old['text'])
    title = retitle(ctx['title'], swaps)
    changes = [[lines[p]['text'], lines[p]['name'] or lines[p]['label'], None if not after[p]['weight_g'] and lines[p]['weight_g'] else _edited_text(lines[p], after[p]),
                after[p]['name'] if after[p]['label'] != lines[p]['label'] else None] for p in sorted(edited)]
    kept = [l['name'] or l['label'] for p, l in lines.items() if p not in edited]
    amounts = [(lines[p]['text'], lines[p]['name'] or lines[p]['label'], f"{round(after[p]['weight_g'], 1):g}g",
                [(l['text'], l['name'] or l['label']) for q, l in lines.items() if q != p])
               for p in sorted(edited) if after[p]['weight_g'] and after[p]['weight_g'] != lines[p]['weight_g']]
    steps, rewritten, reason = _rewritten_steps(ctx['title'], title, list(ctx['steps']), changes, kept, [l['text'] for l in lines.values()], ingredients, amounts)
    return dict(recipe_id=recipe_id, region=ctx['region'], title=title, serves=ctx['serves'], ingredients=ingredients,
                changed_lines=changed, steps=steps, steps_rewritten=rewritten, steps_reason=reason, duration_min=ctx['duration'])
