"""Regression tests for the 29 Nov owner rules:

- a line that states no quantity gets a reviewed portion-default estimate
  (status ``portion_default_estimate``), not ``excluded_zero_quantity`` — but only
  when the food has a reviewed per-item weight;
- a re-profile from the stored gross ``original_weight_g`` applies a drain/piece
  convention exactly once (no double drain).
"""
from recipe_wrangler.matching.quantities import (
    effective_quantity,
    portion_default_estimate,
    resolve_quantity,
)


def test_bare_name_without_amount_gets_reviewed_default():
    q = resolve_quantity("feijoas", 0, "feijoas")
    assert q["quantity_status"] == "portion_default_estimate"
    assert q["weight_g"] == 40.0  # reviewed each-weight for feijoas
    assert q["quantity_assumption"]["source"] == "reviewed_portion_reference_v1"


def test_leading_count_is_honoured():
    q = resolve_quantity("clementines", 0, "3 clementines")
    assert q["quantity_status"] == "portion_default_estimate"
    assert q["weight_g"] == 3 * 74.0


def test_portion_word_falls_back_to_per_item():
    q = resolve_quantity("feijoas", 0, "1 portion feijoas")
    assert q["quantity_status"] == "portion_default_estimate"
    assert q["weight_g"] == 40.0


def test_food_without_reviewed_default_stays_excluded():
    q = resolve_quantity("water", 0, "water")
    assert q["quantity_status"] == "excluded_zero_quantity"
    assert q["weight_g"] == 0


def test_drain_applies_exactly_once_from_gross_input():
    # Stored bean row: original_weight_g 425.24 (gross can), weight_g 255.14 (drained).
    line = "1 can (15 ounces) black beans, drained and rinsed"
    gross = 425.242846875
    q = resolve_quantity("black beans", gross, line)
    eff = effective_quantity(q, line)
    assert abs(eff["weight_g"] - 255.145708125) < 1e-6  # 0.6 x gross, exactly once
    assert eff["quantity_status"] == "adjusted_input_quantity_estimate"


def test_effective_weight_as_input_is_not_re_drained_by_backfill_convention():
    # The backfill now feeds original_weight_g; feeding the already-effective
    # weight_g would double-drain (153.09) — guard the convention, not the value.
    line = "1 can (15 ounces) black beans, drained and rinsed"
    stored = resolve_quantity("black beans", 425.242846875, line)
    stored = effective_quantity(stored, line)
    again = effective_quantity(resolve_quantity("black beans", stored["weight_g"], line), line)
    assert again["weight_g"] < stored["weight_g"]  # documents the double-drain the fix avoids
