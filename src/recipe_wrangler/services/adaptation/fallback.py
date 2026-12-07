"""User budget and time limits, and the fallback when there is no substitution: similar recipes that do better on the mode's goal."""
from __future__ import annotations

import re

from recipe_wrangler.tools import es_recipe_search as es

from .combined import MIN_CO2_CUT, MIN_POINTS
from .dish_type import dish_type, same_type

COST_LEVELS = ('low', 'medium', 'high')
# words that say nothing about which dish it is
FILLER = frozenset('a an and the with of in on for to or from my our style easy quick simple homemade healthy recipe'.split())


def dish_words(title):
    return ' '.join(w for w in re.findall(r'[^\W\d_]+', title.lower()) if w not in FILLER)


def _search(body):
    settings = es.get_settings()
    url = f"{settings.elastic_url}/{settings.elastic_index}/_search"
    return es.post_query_with_retry(url, body, timeout=settings.elastic_timeout).json()['hits']['hits']


def recipe_doc(recipe_id):
    hits = _search({'size': 1, 'query': {'term': {'recipe_id': recipe_id}},
                    '_source': ['title', 'course_types', 'duration', 'cost_category', 'sust_per_serving', 'nutri_points_*']})
    return hits[0]['_source'] if hits else None


def over_limits(doc, max_minutes, max_cost):
    """The user's limits the recipe itself breaks. An unknown value breaks nothing."""
    over = []
    if max_minutes and (doc.get('duration') or 0) > max_minutes:
        over.append('time')
    if max_cost and doc.get('cost_category') in COST_LEVELS[COST_LEVELS.index(max_cost) + 1:]:
        over.append('cost')
    return over


def _same_dish(doc, candidates):
    """Candidates of the original's kind of dish, one per title. A dish of unknown kind is not filtered."""
    kind = dish_type(doc['title'], doc.get('course_types'))
    unique = {}
    for c in candidates:
        if kind == 'unknown' or same_type(kind, dish_type(c['title'], c.get('course_types'))):
            unique.setdefault(c['title'].strip().lower(), {k: v for k, v in c.items() if k != 'course_types'})
    return list(unique.values())


def similar_recipes(recipe_id, doc, mode, region, allergens=(), diet=None, max_minutes=None, max_cost=None, limit=3):
    """Same kind of dish (title words, else course), most similar title first, better on the mode's goal, within the limits. Recipes of known cost come first; unknown cost only if none."""
    region = es._resolve_region(region)
    field = f'nutri_points_{region}' if mode == 'nutrition' else 'sust_per_serving'
    value = doc.get(field)
    words = dish_words(doc.get('title') or '')
    if value is None or not words:
        return []
    better = {'lte': value - MIN_POINTS if mode == 'nutrition' else value * (1 - MIN_CO2_CUT)}
    body = es.build_es_query(es.RecipeSearchConstraints(
        exclude_allergens=list(allergens), diet_tags=[diet] if diet else [],
        max_duration_minutes=max_minutes, region=region, limit=100))
    query = body['query']['bool']
    query['must'].append({'match': {'title': {'query': words}}})
    body['sort'] = ['_score', {'id': 'asc'}]
    query['filter'].append({'range': {field: better}})
    query['must_not'].append({'term': {'recipe_id': recipe_id}})
    body['_source'] = ['recipe_id', 'title', 'course_types', 'duration', 'cost_category', 'sust_per_serving', f'nutri_score_{region}', field]
    cost_passes = [None]
    if max_cost:
        cost_passes = [{'terms': {'cost_category': list(COST_LEVELS[:COST_LEVELS.index(max_cost) + 1])}},
                       {'bool': {'must_not': {'exists': {'field': 'cost_category'}}}}]
    base = list(query['filter'])
    for cost in cost_passes:
        query['filter'] = base + ([cost] if cost else [])
        found = _same_dish(doc, [h['_source'] for h in _search(body)])
        if found:
            return found[:limit]
    return []
