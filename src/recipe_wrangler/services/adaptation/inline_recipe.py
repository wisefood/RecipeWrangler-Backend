"""Adapt a recipe we do not store: rebuild what the engines read from the /profile response the caller sends back.

The profile is trusted no further than a stored one: the engines' loader checks every food record against the release and the
evaluator must reproduce the sent totals and Nutri-Score. Nothing is written."""
from __future__ import annotations

import copy
import threading
from collections import OrderedDict

from recipe_wrangler.repositories import matching_store as store

from . import inline_stages, stored_swaps
from .adaptation_row import compute_adaptation_row
from .comparison_store import ComparisonLoadError, load_active_snapshot
from .nutrition_adaptation import make_evaluator
from .service import _region_to_source

MAX_LINES = 100


class _Bounded(OrderedDict):
    """A dict that keeps its newest ``maxsize`` entries (least recently written or read first out).

    Both caches below are keyed by hashes of recipes callers send, so without a bound they grow with every
    distinct recipe pasted into /adapt (RW-14)."""

    def __init__(self, maxsize: int):
        super().__init__()
        self.maxsize = maxsize
        self._lock = threading.Lock()

    def __getitem__(self, key):
        with self._lock:
            value = super().__getitem__(key)
            self.move_to_end(key)
            return value

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __setitem__(self, key, value):
        with self._lock:
            super().__setitem__(key, value)
            self.move_to_end(key)
            while len(self) > self.maxsize:
                self.popitem(last=False)


_MAX_BUILT = 256
# per process; the key is a hash of the recipe, so an entry cannot go stale, only old
_BUILT: _Bounded = _Bounded(_MAX_BUILT)
_REVIEWS: _Bounded = _Bounded(10_000)  # step checks and swap verdicts, kept out of the database


def _doc(analysis: dict, inline: dict, region: str) -> dict:
    """What the search index would hold for this recipe: what similar recipes are compared against."""
    from recipe_wrangler.catalog.entities import nutri_label
    from recipe_wrangler.pricing.cost_calculator import calculate_recipe_cost_profile
    from recipe_wrangler.pricing.recipe_cost_categories import (
        load_recipe_cost_calibration,
    )
    from recipe_wrangler.tools.es_recipe_search import _resolve_region

    suffix = _resolve_region(region)
    score = analysis.get('nutri_score') or {}
    profile = inline['active']['profile']
    lines = [{'name': d.get('ingredient') or d.get('name'), 'weight_g': d['weight_g'], 'position': n} for n, d in enumerate(profile['details']) if d['weight_g'] > 0]
    serves = profile.get('serves')
    cost = calculate_recipe_cost_profile(lines, serves, region, calibration=load_recipe_cost_calibration(region)) if serves and lines else {}
    return {'title': analysis.get('title'), 'course_types': analysis.get('course_types') or [], 'duration': analysis.get('total_time') or None,
            'serves': serves, 'cost_category': cost.get('recipe_cost_category'), 'sust_per_serving': analysis.get('total_sustainability_per_serving'),
            f'nutri_points_{suffix}': score.get('score'), f'nutri_score_{suffix}': nutri_label(score.get('nutri_score'))}


class AnalysisError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _inline(analysis: dict, region: str) -> dict:
    """{'active': what `active_profile` returns, 'recipe': what `fetch_recipe_info_by_id` returns} for one /profile response."""
    from recipe_wrangler.tools.recipe_profiling_tool import _extract_clean_totals

    source = _region_to_source(region)
    if analysis.get('nutrition_source') != source:
        raise AnalysisError('analysed_for_another_region')
    lines = analysis.get('ingredients')
    if not isinstance(lines, list) or not 0 < len(lines) <= MAX_LINES or not all(isinstance(x, dict) for x in lines):
        raise AnalysisError('analysis_incomplete')
    details = [dict(x, original_ingredient_text=x.get('original_ingredient_text') or x.get('name') or x.get('ingredient')) for x in lines]
    totals = analysis.get('profiling_totals')
    key = analysis.get('nutrition_source_key')
    clean = _extract_clean_totals(totals, f'_{key}' if key else '', allow_missing=True) if isinstance(totals, dict) else None
    serves = analysis.get('serves')
    record = {'nutrition_source': source, 'title': analysis.get('title'), 'nutrition_profiling_details': details,
              'total_nutrients': clean,
              'total_nutrients_per_serving': {k: None if v is None else v / serves for k, v in clean.items()} if clean and serves else None,
              'nutri_score': analysis.get('nutri_score'), 'nutri_score_breakdown': analysis.get('nutri_score_breakdown'),
              'profiling_quality': analysis.get('profiling_quality'), 'trace': analysis}
    built = store.record_profile(record)
    if built is None or not record['total_nutrients_per_serving']:
        raise AnalysisError('analysis_incomplete')
    release_id, version, _, profile = built
    if release_id != store.deployment()['release_id']:
        raise AnalysisError('profile_outdated')
    recipe_id = 'inline:' + store.digest([source, analysis.get('title'), analysis.get('directions'), profile])[:32]
    return {'active': {'run_id': recipe_id, 'recipe_id': recipe_id, 'nutrition_source': source, 'release_id': release_id,
                       'mechanism_version': version, 'input_hash': recipe_id, 'profile': profile},
            'recipe': {'recipe_id': recipe_id, 'title': analysis.get('title'), 'serves': profile.get('serves'),
                       'original_ingredients': [x['original_ingredient_text'] for x in details],
                       'instructions': analysis.get('directions') or []}}


def adapt(payload) -> dict:
    """The adaptation row for `AnalysedRecipeRequest`, computed now with the same code as a stored recipe's."""
    region = payload.region
    try:
        inline = _inline(payload.analysis, region)
    except (KeyError, TypeError, AttributeError) as error:
        raise AnalysisError('analysis_incomplete') from error
    recipe_id = inline['recipe']['recipe_id']
    inline['doc'] = _doc(payload.analysis, inline, region)
    inline['reviews'] = _REVIEWS
    token = store.inline_recipe.set(inline)
    try:
        try:  # refuse a changed or partial analysis here, with its reason, instead of a bare 'not_scored' from an engine
            source = inline['active']['nutrition_source']
            snapshot = load_active_snapshot(recipe_id, source, allow_input_estimates=True)
            evaluator, problem = make_evaluator(snapshot, inline['active']['profile'])
        except ComparisonLoadError as error:
            raise AnalysisError(error.reason) from error
        except (KeyError, TypeError, ValueError) as error:
            raise AnalysisError('analysis_incomplete') from error
        if evaluator is None:
            raise AnalysisError(problem)
        client = stored_swaps._Hosted()
        restricted = bool(payload.allergens or payload.diet)
        key = (recipe_id, payload.mode, region)
        row = _BUILT.get(key)
        if row is None:
            row = inline_stages.stored_row(recipe_id, payload.mode, region, client)
            if (row.get('provenance') or {}).get('llm_status') != 'unavailable':
                _BUILT[key] = row
        inline['rows'] = {(payload.mode, region): copy.deepcopy(row)}
        if restricted and stored_swaps.enabled():  # as for our recipes: the user's choice comes from every candidate, each reviewed
            data = _BUILT.get((recipe_id, 'candidates', region)) or stored_swaps.build(recipe_id, region)
            _BUILT[recipe_id, 'candidates', region] = data
            inline['candidates'] = {region: data}
        # as the stored answers were computed: with search when the user asks for a cost or time option
        search = not (payload.cost == payload.time == 'any')
        answer = compute_adaptation_row(recipe_id, payload.mode, region, payload.allergens, payload.diet,
                                        cost=payload.cost, time=payload.time, search=search)
        if (answer.get('provenance') or {}).get('needs_step_review'):
            answer = inline_stages.with_reviewed_steps(answer, client)
        return answer
    finally:
        store.inline_recipe.reset(token)
