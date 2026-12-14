"""Protects the food identity and edible part stated in a database-style line."""
import json
import re
from collections import defaultdict

from recipe_wrangler.matching.anatomy import animal_head_source
from recipe_wrangler.matching.facets import part_matches
from recipe_wrangler.tools import nutrition_match as nm
from recipe_wrangler.utils.food_identity import compare_identities

NO_MATCH = None
EQUIVALENT = {'exact', 'synonym', 'likely_equivalent'}
IDENTITY_RULES = {'identity.distinct_products', 'identity.different_complete_heads'}
PLAIN_RAW_FIELDS = {'raw', 'fresh', 'unprepared'}
COLOURS = {'green', 'red', 'white', 'yellow', 'purple', 'black', 'orange', 'brown'}
FORM_FIELDS = (
    'preservation_methods', 'processes', 'reconstitution_state', 'packing_medium',
    'fat_level', 'fat_content_description', 'sodium_level', 'sugar_level',
    'fortification', 'skin_status', 'bone_status', 'drainage_status',
)


def key(text):
    return ' '.join(nm._ascii_fold(text).casefold().split())


def singular_key(text):
    return ' '.join(nm._singular(token) for token in key(text).split())


class SourceEvidence:
    def __init__(self, path):
        self.concepts = defaultdict(set)
        with path.open() as stream:
            for entry in json.load(stream)['entries']:
                for name in entry['names']:
                    self.concepts[singular_key(name)].add(entry['id'])

    def concepts_for(self, label):
        return self.concepts.get(singular_key(label), set())

    def same_name(self, left, right):
        return (compare_identities(left, right).relation in EQUIVALENT
                or len(self.concepts_for(left) & self.concepts_for(right)) == 1)

    def choose(self, stated, parsed, current, passed, raw, annotate):
        parts = [key(field) for field in stated.split(',')]
        if len(parts) < 2:
            return None
        source = annotate(stated)
        if len(source['foods']) != 1 or not source['main_ingredient']:
            return None

        # A standalone "part only" field defines the edible portion independently
        # of an earlier breed or market-class expression.
        if animal_head_source(source['foods'][0]):
            excluded = self.required_part(parts)
            if excluded and current != NO_MATCH and annotate(current)['facets']['food_part'] != excluded:
                return NO_MATCH, 'source_edible_part'

        # Recover an inverted subtype only if the resulting full name exists
        # in the external vocabulary, e.g. "cheese, swiss".
        if singular_key(parts[0]) == singular_key(parsed):
            full_name = f'{parts[1]} {parts[0]}'
            concept = self.concepts_for(full_name)
            complete = annotate(full_name)['main_ingredient']
            if (complete and singular_key(complete) == singular_key(full_name)
                    and len(concept) == 1 and not concept.intersection(self.concepts_for(parts[0]))):
                candidates = [label for label in passed if concept & self.concepts_for(label)
                              and self.material_agrees(source, annotate(label))]
                if len(candidates) == 1 and candidates[0] != current:
                    return candidates[0], 'source_named_subtype'
                explicit_subtype = current != NO_MATCH and 'raw' in parts and key(current) == parts[1] and len(parts) == 3
                if current != NO_MATCH and not explicit_subtype and not concept.intersection(self.concepts_for(current)):
                    # Preserve a directly stated subtype even when the candidate
                    # has a longer name that is absent from the alias index.
                    if not set(singular_key(full_name).split()) <= set(singular_key(current).split()):
                        return NO_MATCH, 'source_named_subtype_conflict'

        if 'raw' not in parts or not all(field in PLAIN_RAW_FIELDS | COLOURS for field in parts[1:]):
            return None
        if source['facets']['preparation_state'] != 'raw':
            return None
        identity = source['main_ingredient']
        if not self.concepts_for(identity):
            return None
        current_bad = current != NO_MATCH and not self.raw_compatible(source, current, annotate)
        if current != NO_MATCH and not current_bad:
            return None
        candidates = [label for label in passed if self.raw_compatible(source, label, annotate)]
        if not candidates:
            # Only exact standalone external aliases may replace a pure
            # identity veto. Retain the gate's other blocking rules.
            for label, rules in raw.items():
                if (rules and rules <= IDENTITY_RULES
                        and len(self.concepts_for(identity) & self.concepts_for(label)) == 1
                        and self.raw_compatible(source, label, annotate)):
                    candidates.append(label)
        if len(candidates) == 1:
            return candidates[0], 'source_raw_identity'
        if current_bad:
            target = annotate(current)
            added_forms = nm._forms(current) - nm._forms(stated)
            if (target['facets']['preparation_state'] == 'cooked'
                    or added_forms & (nm._DANGEROUS_EXTRA_FORMS | {'snack', 'composite'})):
                return NO_MATCH, 'source_raw_conflict'
        return None

    @staticmethod
    def required_part(fields):
        parts = {value for field in fields if field.endswith(' only')
                 for value, match in part_matches(field)
                 if match.group() == field.removesuffix(' only')}
        return next(iter(parts)) if len(parts) == 1 else None

    @staticmethod
    def material_agrees(source, candidate):
        return all(source['facets'][field] == candidate['facets'][field] for field in FORM_FIELDS)

    def raw_compatible(self, source, label, annotate):
        candidate = annotate(label)
        if len(candidate['foods']) != 1 or not candidate['main_ingredient']:
            return False
        if not self.same_name(source['main_ingredient'], candidate['main_ingredient']):
            return False
        if not self.material_agrees(source, candidate):
            return False
        if candidate['facets']['preparation_state'] not in {None, 'raw'}:
            return False
        if candidate['qualifiers'].get('added_ingredients') or candidate['qualifiers'].get('flavours'):
            return False
        source_label = source['input_text']
        if (nm._forms(label) - nm._forms(source_label)) or not nm._colors_match(source_label, source_label, label):
            return False
        return True
