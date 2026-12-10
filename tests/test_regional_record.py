"""A pick from another country's table moves to the region's own table when that table states the same words."""
import pytest

from recipe_wrangler.matching import runtime
from recipe_wrangler.matching.evaluation.production_catalogue import COLLECTIONS
from recipe_wrangler.matching.source_suitability import regional_record


def row(identifier, label, source='eu', energy=1.0):
    return {'collection': COLLECTIONS[source], 'candidate_id': identifier,
            'annotation': {'label': label, 'values_per_100g': {'energy_kcal': energy}}}


def pick(region, current, rows, source='eu'):
    found = regional_record(region, source, row(*current)['candidate_id'], current[1], rows)
    return found and found['candidate_id']


@pytest.mark.parametrize('picked,own', [('Oil olive', 'Oil, olive'),
                                        ('fresh lemon juice', 'Lemon juice, fresh'),
                                        ('PEPPER, BLACK PEPPER', 'Pepper, black')])
def test_same_words_move_to_cofid_for_irish(picked, own):
    assert pick('irish', ('nevo:1', picked), [row('cofid:1', own), row('ciqual:1', own)]) == 'cofid:1'


def test_the_irish_table_comes_before_cofid():
    assert pick('irish', ('nevo:1', 'Oil olive'),
                [row('cofid:1', 'Oil, olive'), row('abc', 'Oil, olive', 'irish')]) == 'abc'


@pytest.mark.parametrize('region,current,source,own', [
    ('irish', ('nevo:1', 'Oil olive'), 'eu', 'Oil, olive, extra virgin'),  # different words
    ('irish', ('nevo:1', 'Chocolate milk'), 'eu', 'Milk, semi-skimmed'),
    ('irish', ('cofid:9', 'Oil olive'), 'eu', 'Oil, olive'),  # already CoFID
    ('irish', ('abc', 'Oil olive'), 'irish', 'Oil, olive'),  # already Irish
    ('slovenian', ('nevo:1', 'Oil olive'), 'eu', 'Oil, olive'),  # no regional table rule
])
def test_other_picks_stay(region, current, source, own):
    assert pick(region, current, [row('cofid:1', own)], source) is None


def test_two_records_with_the_same_words_are_not_guessed_between():
    assert pick('irish', ('nevo:1', 'Oil olive'), [row('cofid:1', 'Oil, olive'), row('cofid:2', 'Olive oil')]) is None


@pytest.mark.parametrize('reason,moves', [('', True), ('compatible_more_complete_record', True), ('reviewed_alias', False)])
def test_regional_record_is_kept_and_only_its_blanks_are_filled(monkeypatch, reason, moves):
    def facts(identifier, values):
        return {'label': 'Oil, olive', 'native_id': identifier, 'source_key': 'eu', 'values_per_100g': values}

    own = {**row('cofid:17-038', 'Oil, olive'), 'candidate': {'id': 'cofid:17-038'},
           'annotation': facts('cofid:17-038', {'energy_kcal': 899, 'protein_g': None, 'sodium_mg': None})}
    donor = facts('nevo:601', {'energy_kcal': 900, 'protein_g': 0.0, 'sodium_mg': None})
    engine = runtime.MatchingEngine.__new__(runtime.MatchingEngine)
    engine.rows = [own]
    monkeypatch.setattr(runtime, 'calculation_decision',
                        lambda observed, candidate, source, **_: {'values_per_100g': source['values_per_100g']})
    monkeypatch.setattr(engine, '_resolve_any_table', lambda *_: {
        'source_facts': donor, 'observed_facts': {}, 'calculation': {},
        'decision': {'match': {'id': 'nevo:601'}, 'source_key': 'eu', 'reason': reason}}, raising=False)
    result = engine.resolve('olive oil', 'irish')
    assert result['decision']['match']['id'] == ('cofid:17-038' if moves else 'nevo:601')
    if moves:
        assert result['record_fills'] == {'protein_g': {'value': 0.0, 'source': 'nevo:601'}}


def test_coconut_water_record_is_not_taken_for_coconut_milk():
    assert pick('irish', ('ciqual:18041', 'Coconut milk'), [row('cofid:14-820', 'Coconut milk')]) is None
