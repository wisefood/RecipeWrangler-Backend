import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('recompute_co2e', Path(__file__).parents[1] / 'scripts/sustainability/recompute_stored_co2e.py')
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)


def row(*lines):
    return dict(recipe_id='r', nutrition_source='eu', title='t', total=2.0, per_serving=1.0, per_kg=4.0,
                lines=[{'ingredient': n, 'weight_g': w} for n, w in lines], old_mass=100.0, energy=300.0, energy_serving=100.0, had_co2=True, quality={'serves': 2})


def test_unscored_weight_removes_the_footprint():
    out = M.recompute(row(('onion', 100), ('potica dough', 100)))
    assert out['total'] is out['per_serving'] is out['per_kg'] is None
    assert M.search_values([out]) == {'r': {}}


def test_scored_recipe_keeps_servings_and_cooked_weight_basis():
    out = M.recompute(row(('onion', 100)))
    assert out['per_serving'] == pytest.approx(out['total'] / 3)  # the nutrition servings, not the old CO2e ones
    assert out['per_kg'] == 4.0 * out['total'] / 2.0
