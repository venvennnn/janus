"""Hand-checked formulas for the lab's statistical helpers."""

import numpy as np

from janus.lab.stats import (
    benjamini_hochberg,
    bootstrap_mean_ci,
    disparate_impact,
    group_rates,
    mann_whitney_auc,
    rate_ratio_ci,
)
from janus.lab.text import fill, stray_digits


def test_disparate_impact_is_exactly_half():
    # 4/4 approved in A and 3/6 approved in B. 0.5 / 1.0 = 0.5.
    approved = np.array([1, 1, 1, 1, 1, 1, 1, 0, 0, 0], dtype=float)
    groups = np.array(list("AAAABBBBBB"))
    rows = group_rates(approved, groups)
    impact = disparate_impact(rows)
    assert impact["reference"] == "A"
    assert impact["reference_rate"] == 1.0
    assert rows[1]["rate"] == 0.5
    assert impact["min_ratio"] == 0.5
    assert impact["comparisons"][0]["difference"] == -0.5
    interval = rate_ratio_ci(approved, groups, "B", "A", seed=1, n_boot=200)
    assert interval["estimate"] == 0.5
    assert 0 <= interval["ci_low"] <= 0.5 <= interval["ci_high"]


def test_bootstrap_interval_matches_percentile_formula():
    values = np.array([1.0, 2.0, 3.0, 4.0])
    result = bootstrap_mean_ci(values, seed=1, n_boot=100)
    assert result["estimate"] == 2.5
    rng = np.random.Generator(np.random.PCG64(1))
    draws = rng.integers(0, 4, size=(100, 4))
    means = values[draws].mean(axis=1)
    low, high = np.quantile(means, [0.025, 0.975])
    assert result["ci_low"] == float(low)
    assert result["ci_high"] == float(high)


def test_benjamini_hochberg_matches_the_formula():
    # Sorted p: 0.01, 0.03, 0.04 with m = 3.
    # Raw: 0.03, 0.045, 0.04. Enforced from the right: 0.03, 0.04, 0.04.
    adjusted = benjamini_hochberg([0.01, 0.04, 0.03, None])
    assert adjusted[3] is None
    assert abs(adjusted[0] - 0.03) < 1e-12
    assert abs(adjusted[2] - 0.04) < 1e-12
    assert abs(adjusted[1] - 0.04) < 1e-12


def test_auc_of_a_perfect_ranking_is_one():
    labels = np.array([0, 0, 1, 1])
    scores = np.array([0.1, 0.2, 0.8, 0.9])
    assert mann_whitney_auc(labels, scores) == 1.0


def test_report_template_rejects_a_typed_digit():
    assert stray_digits("The rate is {{gameability.flip_rate_text}}.") is False
    assert stray_digits("The rate is 58 percent.") is True
    filled = fill("Flip rate {{flip_rate_text}}.", {"flip_rate_text": "12.0%"})
    assert filled == "Flip rate 12.0%."
