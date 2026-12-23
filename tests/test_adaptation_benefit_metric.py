"""benefit.metric names what a nutrition swap improves most, not the first nutrient that moved at all."""
import copy
import importlib.util
from pathlib import Path

from recipe_wrangler.services.adaptation import nutrition_adaptation as sg

# Wholemeal pasta in a turkey pasta (stored IE answer, 14 Dec): fibre 3.8 -> 5.3 g, sugar 4.22 -> 4.07 g.
PASTA_BEFORE = dict(energy_kcal=419.535, sugar_g=4.215, saturated_fat_g=4.515, sodium_mg=231.076, fibre_g=3.806, protein_g=25.975,
                    fat_g=17.028, carbohydrate_g=42.211)
PASTA_AFTER = dict(energy_kcal=423.035, sugar_g=4.065, saturated_fat_g=4.58, sodium_mg=233.176, fibre_g=5.256, protein_g=26.225,
                   fat_g=17.328, carbohydrate_g=38.211)


PASTA_SWAP = [{'category': 'wholemeal_pasta', 'reason': 'use wholemeal pasta in place of white pasta', 'source_line': '200g penne pasta'}]


def answer(metric_name='sugar_g', before=PASTA_BEFORE, after=PASTA_AFTER, swap=PASTA_SWAP):
    return {'status': 'adapted', 'swap': copy.deepcopy(swap), 'nutrients_per_serving': {'before': dict(before), 'after': dict(after)},
            'benefit': {'facet': 'nutrition', 'tip': 't', 'metric': {'name': metric_name, 'unit': 'per serving', 'before': before[metric_name],
                                                                     'after': after[metric_name], 'change': round(after[metric_name] - before[metric_name], 3),
                                                                     'grade_before': 'Nutriscore_A', 'grade_after': 'Nutriscore_A'}}}


def test_wholemeal_swap_leads_with_fibre_not_a_tiny_sugar_dip():
    improvements = sg.improvements_of(PASTA_BEFORE, PASTA_AFTER)
    assert improvements[0]['metric'] == 'sugar_g'  # the fixed order the old code took the first of
    assert sg.lead_improvement(improvements, PASTA_SWAP) == 'fibre_g'


def test_wholegrain_swaps_are_recognised_from_category_label_or_reason():
    for change in ({'category': 'brown_rice'}, {'candidate_label': 'Barley, wholegrain, raw'}, {'reason': 'swap Rice multi-grain raw for Quinoa raw'},
                   {'category': 'wholemeal_flour'}, {'candidate_label': 'Oats, rolled'}):
        assert sg.is_wholegrain_swap([change]), change
    for change in ({'category': 'canned_beans_to_cooked'}, {'category': 'descriptor_lower-salt'}, {'candidate_label': 'Goat cheese'},
                   {'reason': 'use a lower-salt version of the same food'}, {'category': 'brand_swap'}):
        assert not sg.is_wholegrain_swap([change]), change
    assert not sg.is_wholegrain_swap(None)


def test_fibre_from_a_non_wholegrain_swap_does_not_lead():
    # Tinned to cooked beans (stored IE answer): 25% less sodium is the point; +36% fibre is a food-table difference.
    imps = [{'metric': 'sugar_g', 'gain_per_serving': 0.3, 'relative': 0.04}, {'metric': 'sodium_mg', 'gain_per_serving': 156.36, 'relative': 0.25},
            {'metric': 'fibre_g', 'gain_per_serving': 2.76, 'relative': 0.36}, {'metric': 'protein_g', 'gain_per_serving': 0.79, 'relative': 0.03}]
    assert sg.lead_improvement(imps, [{'category': 'canned_beans_to_cooked'}]) == 'sodium_mg'
    assert sg.lead_improvement(imps, [{'category': 'brown_rice'}]) == 'fibre_g'


def test_protein_never_leads_unless_it_is_the_only_gain():
    # Low-sodium salt and light mozzarella (stored HU answer): protein +58% must not outrank sodium -49%.
    imps = [{'metric': 'saturated_fat_g', 'gain_per_serving': 1.825, 'relative': 0.24}, {'metric': 'sodium_mg', 'gain_per_serving': 292.25, 'relative': 0.49},
            {'metric': 'protein_g', 'gain_per_serving': 5.7, 'relative': 0.58}]
    assert sg.lead_improvement(imps, [{'category': 'light_mozzarella'}]) == 'sodium_mg'
    assert sg.lead_improvement([{'metric': 'protein_g', 'gain_per_serving': 2.0, 'relative': 0.1}]) == 'protein_g'


def test_a_tiny_base_does_not_win_on_relative_size():
    before = dict(PASTA_BEFORE, sodium_mg=2.0, saturated_fat_g=6.0)
    after = dict(PASTA_BEFORE, sodium_mg=1.0, saturated_fat_g=4.8)  # sodium "50% less" by 1 mg; saturated fat 20% less by 1.2 g
    assert sg.lead_improvement(sg.improvements_of(before, after)) == 'saturated_fat_g'


def test_without_a_sizable_gain_the_largest_relative_gain_leads():
    before = dict(PASTA_BEFORE, sugar_g=4.0)
    after = dict(PASTA_BEFORE, sugar_g=3.8, sodium_mg=PASTA_BEFORE['sodium_mg'] - 1)  # both gains under half the material amount
    assert sg.lead_improvement(sg.improvements_of(before, after)) == 'sugar_g'
    assert sg.lead_improvement([]) is None


def test_restate_keeps_the_stored_metric_without_a_sizable_lead():
    # Low-sodium salt whose tables show no sodium gain: "2% fewer calories" would be no more honest than what is stored.
    before = dict(PASTA_BEFORE, energy_kcal=100.0, sodium_mg=500.0)
    after = dict(PASTA_BEFORE, energy_kcal=98.0, sodium_mg=500.0)
    stored = answer('sodium_mg', before, after, swap=[{'category': 'low_sodium_salt'}])
    assert not sg.restate_benefit_metric(stored) and stored['benefit']['metric']['name'] == 'sodium_mg'


def test_live_row_reports_the_lead_improvement():
    gates = sg.gates(PASTA_BEFORE, PASTA_AFTER, 'Nutriscore_A', 'Nutriscore_A')
    changes = [{'position': 0, 'source_line': '200g penne pasta', 'candidate_label': 'Pasta, dry, wholewheat, raw', 'category': 'wholemeal_pasta'}]
    result = {'recipe_id': 'r1', 'title': 'T', 'outcome': 'adapted',
              'adaptation': {'changes': changes, 'gates': gates, 'grade_before': 'Nutriscore_A', 'grade_after': 'Nutriscore_A',
                             'before_per_serving': PASTA_BEFORE, 'after_per_serving': PASTA_AFTER},
              'card': {'ingredients': [{'old': '200g penne pasta', 'new': '200g wholemeal penne'}], 'notes': [], 'instructions': ['1. Boil.']}}
    metric = sg.live_row(result, 'IE')['benefit']['metric']
    assert metric['name'] == 'fibre_g' and metric['before'] == 3.806 and metric['after'] == 5.256 and metric['change'] == 1.45


def test_restate_fixes_a_stored_answer_once():
    stored = answer('sugar_g')
    assert sg.restate_benefit_metric(stored)
    metric = stored['benefit']['metric']
    assert (metric['name'], metric['before'], metric['after'], metric['change']) == ('fibre_g', 3.806, 5.256, 1.45)
    assert metric['grade_before'] == 'Nutriscore_A' and metric['unit'] == 'per serving'  # the rest of the metric is kept
    assert not sg.restate_benefit_metric(stored)  # running it again changes nothing


def test_restate_leaves_other_answers_alone():
    for other in (
        {'status': 'no_suggestion', 'benefit': None},
        {'benefit': {'metric': {}}},  # enrichment ("serve it with") has no per-nutrient metric
        {'benefit': {'metric': {'name': 'co2e_kg_per_serving'}}, 'nutrients_per_serving': {'before': PASTA_BEFORE, 'after': PASTA_AFTER}},
        {'benefit': {'metric': {'name': 'sugar_g'}}, 'nutrients_per_serving': {'before': {'sugar_g': 4.0}, 'after': {'sugar_g': 3.0}}},  # incomplete values
        answer('fibre_g'),  # already the lead
    ):
        before = copy.deepcopy(other)
        assert not sg.restate_benefit_metric(other) and other == before


def test_migration_restates_column_answer_and_every_option():
    path = Path(__file__).resolve().parents[1] / 'alembic' / 'versions' / '20261214_0019_nutrition_benefit_lead_metric.py'
    spec = importlib.util.spec_from_file_location('migration_0019', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    default = answer('sugar_g')
    column = copy.deepcopy(default['benefit'])
    options = {'same:any': answer('sugar_g'), 'cheaper:any': {'status': 'no_suggestion'}}
    benefit, out, opts, changed = migration.restate_row(column, default, options)
    assert changed
    assert benefit['metric']['name'] == out['benefit']['metric']['name'] == opts['same:any']['benefit']['metric']['name'] == 'fibre_g'
    assert opts['cheaper:any'] == {'status': 'no_suggestion'}
    assert not migration.restate_row(benefit, out, opts)[3]
