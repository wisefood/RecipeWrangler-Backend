"""Resolve recipe amounts before, and independently of, regional food matching."""
from __future__ import annotations

import copy
import math
import re

from recipe_wrangler.matching.evaluation.annotation_experiment import prepare_phrase
from recipe_wrangler.matching.norwegian_portions import piece_grams
from recipe_wrangler.matching.reviewed_aliases import STOCK_FROM_POWDER
from recipe_wrangler.matching.source_evidence import stated_weight,quantity_source_fragment
from recipe_wrangler.repositories.matching_store import digest
from recipe_wrangler.tools.nutrition_completeness import finite, contribution, completeness, METRICS
from recipe_wrangler.tools.reviewed_item_weights import reviewed_item_grams, reviewed_default_unit
from recipe_wrangler.utils.seasoning_quantities import seasoning_quantity_assumption

QUANTITY_VERSION='shared_source_quantities_v5_per_serving_scope'


def effective_quantity(quantity: dict, original: str, matched: str='', *, version: str=QUANTITY_VERSION,
                       region: str | None=None) -> dict:
    """Retain gross source evidence separately from an estimated edible mass."""
    result = copy.deepcopy(quantity)
    effective = adjusted_weight(quantity['weight_g'], original, matched)
    method = 'source_piece_or_drainage_convention'
    if (region == 'irish' and effective == quantity['weight_g'] > 0
            and quantity.get('quantity_status') == 'retained_input_quantity_unverified'):
        pieces = piece_grams(original)
        cubes = stock_cube_grams(original, quantity['weight_g'])
        if pieces is not None:
            effective, method = pieces, 'norwegian_piece_weight_is2286'
        elif cubes is not None:
            effective, method = cubes, 'oxo_stock_cube_5_9g'
    if effective != quantity['weight_g']:
        result.update(weight_g=effective, quantity_evidence=None,
            source_quantity_evidence=copy.deepcopy(quantity.get('quantity_evidence')),
            quantity_status='adjusted_input_quantity_estimate',
            quantity_adjustment={'version': version, 'input_weight_g': quantity['weight_g'],
                'effective_weight_g': effective, 'method': method})
    return result


def stock_cube_grams(original: str, weight: float) -> float | None:
    """OXO cubes are 5.9 g (12 in 71 g); replaces the 10 g default for ordinary cubes, not low or reduced salt ones."""
    text = original.casefold()
    count = re.match(r'^\s*(\d+(?:\.\d+)?|[½¼])\s+(?:[a-z]+\s+)?stock cubes?\b', text)
    if not count or re.search(r'\b(?:low|reduced)\b', text):
        return None
    number = {'½': .5, '¼': .25}.get(count[1]) or float(count[1])
    # A weight other than the 10 g default came from somewhere better.
    return number * 5.9 if math.isclose(weight, number * 10, rel_tol=.01) else None


def valid_quantity_adjustment(detail: dict) -> bool:
    """Verify the recorded convention; its output remains an estimate."""
    try:
        expected = effective_quantity(resolve_quantity(detail['ingredient'], detail['original_weight_g'],
            detail['original_ingredient_text'], detail.get('source_quantity_evidence'),
            serves=(detail.get('per_serving_mass_evidence') or {}).get('serves')),
            detail['original_ingredient_text'], detail.get('matched_nutritional_ingredient') or '', version=detail.get('quantity_version', QUANTITY_VERSION),
            region=detail.get('source'))
        return all(detail.get(key) == expected.get(key) for key in (
            'weight_g', 'quantity_status', 'quantity_evidence', 'source_quantity_evidence', 'quantity_adjustment', 'per_serving_mass_evidence'))
    except (ValueError, TypeError, KeyError):
        return False


def per_person_weight(weight: float, original: str, serves: float) -> float:
    """"60 g rice per person" is a per-serving amount; a weight already scaled stays as it is."""
    stated=re.match(r'^\s*(\d+(?:\.\d+)?)\s*g\b([^()\[\];:\n]*?)\bper (?:person|portion|serving)\b',original,re.I)
    if (not stated or re.search(r'\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|few|several)\b',stated[2],re.I)
            or not math.isclose(weight,float(stated[1]),rel_tol=.01)):
        return weight
    if not math.isfinite(serves) or serves<=0:
        raise ValueError('Per-serving amounts require a positive finite serving count')
    return float(stated[1])*serves


# Grams per piece, from recipes that state them: cutlets 33-50 g, shank meat 150-200 g.
_PIECE_GRAMS=((r'\blamb\b.*\bcutlets?\b',50.0),(r'\blamb\b.*\bshanks?\b',175.0))
# A 400 g tin of pulses drains to 240 g on labels.
_DRAINED_LEGUME_SHARE=.6


def adjusted_weight(weight: float, original: str, matched: str='') -> float:
    """Whole-piece counts and drained tins, which a stated or estimated gross weight overstates."""
    text=original.casefold()
    # "2 l stock, made with 3 tsp bouillon powder": the matched powder is weighed, not the water (4 g per tsp).
    made=STOCK_FROM_POWDER.search(text)
    if made and weight>0 and re.search(r'powder|granules|cube',matched or '',re.I):
        return float(made[1])*(4.0 if made[2] in {'tsp','teaspoon','teaspoons'} else 12.0)
    # "1 small carrot (about 60 g)": the stated weight of the one piece beats the size estimate.
    # A container's "about" weight is the gross tin or jar: the drained rule below still applies to it.
    about=re.match(r'^\s*(?:1|one|a)\s(?![^(]*\beach\b)[^(\d]*\(about (\d+(?:\.\d+)?)\s*g\)',text)
    if about and weight>0 and not re.search(r'\b(?:cans?|tins?|jars?|packs?|packets?|cartons?|pouch(?:es)?)\b',text):return float(about[1])
    count=re.match(r'^\s*(\d+)\b(?!\s*(?:g|kg|x|×|-))',text)
    if count and not re.search(r'\d\s*(?:g|kg)\b',text):
        for pattern,grams in _PIECE_GRAMS:
            if re.search(pattern,text):return float(count[1])*grams
    # Drained when the line says so or the matched food is the drained one; a line with no amount names a food, not a tin.
    if (weight>=150 and re.search(r'\b(?:cans?|tins?|tinned|canned)\b',text) and re.search(r'\d|\ba\b|\bone\b',text)
            and (re.search(r'\b(?:drained|rinsed)\b',text) or 'drained' in (matched or '').casefold())
            and re.search(r'\b(?:(?:butter)?beans?|chick ?peas?|lentils?|garbanzos?)\b',text) and not re.search(r'drained weight|\d\s*g\s+drained|\bor\b',text)):
        return weight*_DRAINED_LEGUME_SHARE
    # Brined olives drain to about half the tin on labels.
    if (weight>=150 and re.search(r'\bolives\b',text) and re.search(r'\b(?:cans?|tins?)\b',text)
            and not re.search(r'drained weight|\d\s*g\s+drained|\bor\b|\boil\b',text)):
        return weight*.5
    return weight


_PORTION_UNITS = {'portion', 'portions', 'serving', 'servings', 'serve', 'serves'}


def portion_default_estimate(name: str, original: str) -> dict | None:
    """Reviewed portion default for a line that states no amount (owner rule, 29 Nov).

    Only foods with a reviewed per-item/container weight get an estimate; anything
    else stays excluded. A leading count is honoured ("30 raw cashew nuts" -> 30 x
    per-item grams); "portion"/"serving" lines fall back to the per-item default.
    """
    text = str(original or '').casefold()
    m = re.match(r'^\s*(\d+(?:\.\d+)?)\s+([a-z]+)', text)
    qty = float(m.group(1)) if m else 1.0
    unit = m.group(2) if m else None
    if unit in _PORTION_UNITS:
        unit = 'each'
    candidates = [unit] if unit else []
    default_unit = reviewed_default_unit(name)
    if default_unit:
        candidates.append(default_unit)
    candidates.append('each')
    for cand in candidates:
        found = reviewed_item_grams(name, cand, qty if cand == unit else 1.0, text)
        if found is not None:
            grams_per_unit, label = found
            return {'policy': 'portion_default', 'unit': cand, 'grams_per_unit': grams_per_unit,
                    'label': label, 'count': qty, 'weight_g': qty * grams_per_unit,
                    'source': 'reviewed_portion_reference_v1'}
    return None


def resolve_quantity(name: str, weight: float, original: str='', evidence: dict | None=None, *, serves: float | None=None) -> dict:
    if finite(weight) is None:raise ValueError('Ingredient weight must be finite and nonnegative')
    original_weight = weight
    if serves is not None:
        weight = per_person_weight(weight, original, serves)
    # A deliberately excluded occurrence must remain excluded.
    if weight==0:evidence=None
    elif evidence is None and original:
        # An unquantified serving extra is not another measured ingredient.
        fragment=quantity_source_fragment(name,original)
        identity=re.sub(r',\s*plus extra to serve\s*$','',fragment,flags=re.IGNORECASE)
        evidence=stated_weight(name,fragment,source_name=prepare_phrase(identity))
    if evidence is not None:
        if finite(evidence.get('weight_g')) is None or evidence['weight_g']<=0:
            raise ValueError('Invalid source quantity evidence')
        if evidence.get('kind') not in {'explicit_source_mass','source_volume_estimate'}:
            raise ValueError('Unsupported source quantity evidence')
        # Frozen evidence must still satisfy today's per-item/package safeguards.
        parsed=stated_weight(name,evidence.get('source_line') or '')
        if parsed is None:evidence=None
        elif parsed['kind']!=evidence['kind'] or not math.isclose(parsed['weight_g'],evidence['weight_g'],rel_tol=1e-9):
            raise ValueError('Source quantity evidence disagrees with its source line')
    result = {'original_weight_g':original_weight,'weight_g':evidence['weight_g'] if evidence else weight,
        'quantity_evidence':copy.deepcopy(evidence),
        'quantity_status':evidence['kind'] if evidence else 'excluded_zero_quantity' if weight==0 else 'retained_input_quantity_unverified'}
    assumption = seasoning_quantity_assumption(name, original) if weight > 0 and evidence is None else None
    if assumption:
        result.update(weight_g=assumption['weight_g'], quantity_status='seasoning_policy_estimate',
                      quantity_assumption=assumption)
    if weight == 0 and result['quantity_status'] == 'excluded_zero_quantity':
        default = portion_default_estimate(name, original)
        if default is not None:
            result.update(weight_g=default['weight_g'], quantity_status='portion_default_estimate',
                          quantity_assumption=default)
    if weight != original_weight:
        result['per_serving_mass_evidence'] = {'kind': 'explicit_source_per_serving_mass',
            'source_line': original, 'input_weight_g': original_weight, 'serves': serves,
            'weight_g': weight, 'version': QUANTITY_VERSION}
    return result


def source_recipe_index(recipes: list[dict]) -> dict:
    """Evidence belongs to a recipe occurrence, never to a nutrition region."""
    result={}
    fields=('parsed_name','baseline_parsed_name','saved_weight_g','original_text','quantity_evidence')
    signature=lambda r:[{f:o.get(f) for f in fields} for o in r['occurrences']]
    for recipe in recipes:
        key=recipe['recipe_id']
        if key in result and signature(result[key])!=signature(recipe):
            raise ValueError('Conflicting source evidence for recipe '+key)
        result[key]=recipe
    return result


_FRYING = re.compile(r'\b(?:for|to)\s+(?:deep[- ]|shallow[- ]|pan[- ])?fry(?:ing)?\b|\bdeep[- ]fry(?:ing)?\b', re.I)
_FAT = re.compile(r'\b(?:oil|lard|ghee|shortening|dripping|fat)\b', re.I)
_NOT_FRIED = re.compile(r'\b(?:oil|lard|ghee|shortening|dripping|water|stock|broth|salt)\b', re.I)
# Absorbed frying fat: about 10% of the fried food's pre-fry weight (recipe-software convention; food-service
# frying absorbs 8-25%, Oklahoma State extension). Never more than the oil listed.
FRYING_ABSORPTION_SHARE = 0.10


def apply_frying_oil_absorption(names: list[str], originals: list[str], quantities: list[dict]) -> list[dict]:
    """Oil listed "for frying" stays in the pan; count only what the food absorbs."""
    food = sum(q['weight_g'] for n, q in zip(names, quantities) if not _NOT_FRIED.search(n))
    for name, original, q in zip(names, originals, quantities):
        # "2 tablespoons oil, melted, plus extra for frying": the listed amount goes into the dish.
        if _FAT.search(name) and _FRYING.search(original or '') and not re.search(r'\b(?:plus|extra)\b', original, re.I) and q['weight_g'] > 0:
            absorbed = min(q['weight_g'], FRYING_ABSORPTION_SHARE * food)
            if absorbed < q['weight_g']:
                q.update(weight_g=absorbed, quantity_evidence=None, quantity_status='frying_oil_absorption_estimate',
                         quantity_assumption={'policy': 'frying_oil_absorption', 'share_of_food_weight': FRYING_ABSORPTION_SHARE,
                                              'listed_oil_g': q['original_weight_g'], 'fried_food_g': food, 'weight_g': absorbed})
    return quantities


def recipe_inputs(names: list[str], weights: list[float], originals: list[str],
                  source_recipe: dict | None=None, *, serves: float | None=None) -> dict:
    if not len(names)==len(weights)==len(originals):raise ValueError('Ingredient/quantity/context lengths differ')
    names=list(names);weights=list(weights);originals=list(originals);evidence=[None]*len(names)
    if source_recipe:
        occurrences=source_recipe['occurrences']
        if len(occurrences)!=len(names) or any(
            (o.get('baseline_parsed_name') or o['parsed_name'])!=name or o['saved_weight_g']!=weight
            for o,name,weight in zip(occurrences,names,weights,strict=True)):
            raise ValueError('Source quantity evidence does not align with saved ingredients')
        names=[o['parsed_name'] for o in occurrences]
        originals=[o['original_text'] for o in occurrences]
        evidence=[o.get('quantity_evidence') for o in occurrences]
    quantities=apply_frying_oil_absorption(names,originals,
        [resolve_quantity(n,w,o,e,serves=serves) for n,w,o,e in zip(names,weights,originals,evidence,strict=True)])
    return {'names':names,'weights':weights,'originals':originals,'quantities':quantities,
        'quantity_input_hash':digest([QUANTITY_VERSION,names,weights,originals,quantities]),
        'quantity_version':QUANTITY_VERSION}


def update_profile_totals(profile: dict, source: str) -> dict:
    contributions=[contribution(d['values_per_100g'],d['weight_g'],ingredient=d.get('ingredient') or d.get('name')) for d in profile['details']]
    for detail,scaled in zip(profile['details'],contributions,strict=True):detail.update(scaled)
    complete=completeness(contributions,profile.get('serves'))
    rename=lambda m:'carbohydrate_g' if m=='carbs_g' else m
    profile.update(complete)
    profile['clean_totals']={rename(m):v for m,v in complete['complete_totals'].items()}
    profile['clean_totals_per_serving']={rename(m):v for m,v in complete['complete_totals_per_serving'].items()}
    for m in METRICS:
        profile[f'total_{rename(m)}_{source}']=complete['complete_totals'][m]
        profile[f'total_{rename(m)}_per_serving_{source}']=complete['complete_totals_per_serving'][m]
    return profile


def repair_profile(profile: dict, inputs: dict, source: str, version: str) -> dict:
    """Rescale stored compositions; preserve all food selections and observed facets."""
    result=copy.deepcopy(profile)
    if not all(len(inputs[key])==len(result['details']) for key in ('names','weights','originals','quantities')):
        raise ValueError('Profile ingredient/quantity/context alignment differs')
    expected=digest([inputs['quantity_version'],inputs['names'],inputs['weights'],inputs['originals'],inputs['quantities']])
    if expected!=inputs['quantity_input_hash']:raise ValueError('Canonical ingredient context hash differs')
    result.pop('matching_run_id',None)
    result['selection_mechanism_version']=result.get('selection_mechanism_version') or result['mechanism_version']
    result['mechanism_version']=version
    result['quantity_input_hash']=inputs['quantity_input_hash']
    result['quantity_version']=QUANTITY_VERSION
    for position,(detail,quantity) in enumerate(zip(result['details'],inputs['quantities'],strict=True)):
        if detail.get('position')!=position:raise ValueError('Profile occurrence positions differ')
        original=inputs['originals'][position]
        if not isinstance(original,str):raise ValueError('Original ingredient text must be a string')
        previous=detail.get('original_ingredient_text') or ''
        if previous and not original:raise ValueError('Cannot discard saved original ingredient context')
        if previous!=original or (detail.get('ingredient') or detail.get('name'))!=inputs['names'][position]:
            detail['source_context_previous']={'ingredient':detail.get('ingredient') or detail.get('name'),
                'original_ingredient_text':previous,'quantity_input_hash':detail.get('quantity_input_hash')}
            # New source text can change observed state/qualifiers and selection.
            # Quantity-only repair must not pretend those facts were re-matched.
            detail['source_context_status']='requires_rematching'
        detail['ingredient']=detail['name']=inputs['names'][position]
        detail['original_ingredient_text']=original
        detail.update(copy.deepcopy(quantity))
        detail['mechanism_version']=version
        detail['quantity_input_hash']=inputs['quantity_input_hash']
        detail['quantity_version']=QUANTITY_VERSION
    result['source_context_rematch_positions']=[d['position'] for d in result['details']
        if d.get('source_context_status')=='requires_rematching']
    return update_profile_totals(result,source)
