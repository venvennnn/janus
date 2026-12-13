"""Group approval rates, disparate impact, and outcome gaps. No callable model required."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from janus.lab.canon import child_seed
from janus.lab.constants import DI_FAIL, TINY_GROUP
from janus.lab.stats import disparate_impact, group_rates, rate_difference_test, rate_ratio_ci
from janus.lab.text import fmt_ci, fmt_pct


def run_fairness(
    groups_frame: pd.DataFrame,
    columns: list[dict],
    approved: np.ndarray | None,
    y: np.ndarray,
    seed: int,
    n_boot: int,
) -> dict[str, Any]:
    if approved is None:
        return {
            "status": "not_computed",
            "reason": "Group fairness needs a decision for every row.",
            "columns": [],
            "worst_ratio": None,
            "worst_ratio_text": "not computed",
            "ci_text": "not computed",
        }
    protected = [column for column in columns if column["role"] == "protected" and column["name"] in groups_frame.columns]
    if not protected:
        return {
            "status": "not_computed",
            "reason": "No protected columns in the confirmed schema.",
            "columns": [],
            "worst_ratio": None,
            "worst_ratio_text": "not computed",
            "ci_text": "not computed",
        }
    reports = []
    for column in protected:
        reports.append(_column(groups_frame, column, approved, y, seed, n_boot))
    ranked = [item for item in reports if item.get("min_ratio") is not None and not item.get("unranked")]
    worst = min(ranked, key=lambda item: (item["min_ratio"], item["column"])) if ranked else None
    return {
        "status": "ok",
        "reason": None,
        "columns": reports,
        "worst_ratio": None if worst is None else worst["min_ratio"],
        "worst_column": None if worst is None else worst["column"],
        "ci_low": None if worst is None else worst.get("ci_low"),
        "ci_high": None if worst is None else worst.get("ci_high"),
        "p_value": None if worst is None else worst.get("p_value"),
        "worst_ratio_text": "not computed" if worst is None else fmt_pct(worst["min_ratio"]),
        "ci_text": "not computed" if worst is None else worst.get("ci_text", "not computed"),
        "comparison_text": None if worst is None else worst.get("comparison_text"),
        "flag_below": DI_FAIL,
    }


def _column(frame, column, approved, y, seed, n_boot) -> dict[str, Any]:
    name = column["name"]
    labels = _labels(frame[name], name, column["type"])
    approval_rows = group_rates(approved.astype(float), labels)
    outcome_rows = group_rates(y.astype(float), labels)
    outcome_by = {row["group"]: row for row in outcome_rows}
    groups = []
    for row in approval_rows:
        outcome = outcome_by.get(row["group"], {})
        tiny = row["n"] < TINY_GROUP
        tpr, fpr = _rates_at(labels, approved, y, row["group"])
        groups.append(
            {
                "group": row["group"],
                "n": row["n"],
                "tiny": tiny,
                "ranked": not tiny,
                "approval_rate": row["rate"],
                "approval_rate_text": fmt_pct(row["rate"]),
                "outcome_rate": outcome.get("rate"),
                "outcome_rate_text": fmt_pct(outcome.get("rate")),
                "tpr": tpr,
                "fpr": fpr,
                "tpr_text": fmt_pct(tpr),
                "fpr_text": fmt_pct(fpr),
            }
        )
    eligible = [row for row in approval_rows if row["n"] >= TINY_GROUP]
    impact = disparate_impact(eligible, min_n=TINY_GROUP)
    comparison = None
    test = None
    if impact is not None and impact["comparisons"]:
        worst = min(impact["comparisons"], key=lambda item: (item["ratio"] if item["ratio"] is not None else 9, item["group"]))
        test = rate_difference_test(
            approved.astype(float),
            np.asarray(labels),
            worst["group"],
            impact["reference"],
            seed,
            n_boot,
        )
        ratio = rate_ratio_ci(
            approved.astype(float),
            np.asarray(labels),
            worst["group"],
            impact["reference"],
            seed,
            n_boot,
        )
        outcome_gap = _pair_gap(outcome_rows, worst["group"], impact["reference"])
        approval_gap = worst["difference"]
        comparison = (
            f"approved {fmt_pct(worst['rate'])} vs {fmt_pct(impact['reference_rate'])} "
            f"while the positive outcome is {fmt_pct(_rate(outcome_rows, worst['group']))} "
            f"vs {fmt_pct(_rate(outcome_rows, impact['reference']))}"
        )
        return {
            "column": name,
            "status": "ok",
            "groups": groups,
            "reference": impact["reference"],
            "min_ratio": impact["min_ratio"],
            "min_ratio_text": fmt_pct(impact["min_ratio"]),
            "approval_gap": approval_gap,
            "outcome_gap": outcome_gap,
            "approval_gap_abs": None if approval_gap is None else abs(approval_gap),
            "outcome_gap_abs": None if outcome_gap is None else abs(outcome_gap),
            "ci_low": ratio["ci_low"],
            "ci_high": ratio["ci_high"],
            "p_value": None if test is None else test["p_value"],
            "ci_text": fmt_ci(ratio["ci_low"], ratio["ci_high"], percent=True),
            "comparison_text": comparison,
            "unranked": False,
            "flag_below": DI_FAIL,
        }
    return {
        "column": name,
        "status": "ok",
        "groups": groups,
        "reference": None,
        "min_ratio": None,
        "min_ratio_text": "not computed",
        "approval_gap": None,
        "outcome_gap": None,
        "approval_gap_abs": None,
        "outcome_gap_abs": None,
        "ci_low": None,
        "ci_high": None,
        "p_value": None,
        "ci_text": "not computed",
        "comparison_text": "not computed",
        "unranked": True,
        "reason": f"Every group has fewer than {TINY_GROUP} rows, so this column is flagged and not ranked.",
        "flag_below": DI_FAIL,
    }


def _labels(series: pd.Series, name: str, kind: str) -> np.ndarray:
    if kind == "numeric" and (name == "age" or "age" in name.lower().split("_")):
        nums = pd.to_numeric(series, errors="coerce")
        bands = pd.cut(
            nums,
            [-np.inf, 25, 35, 45, 60, np.inf],
            labels=["under_25", "25_to_34", "35_to_44", "45_to_59", "60_plus"],
            right=False,
        )
        return bands.astype(str).to_numpy()
    if kind == "numeric" and series.nunique(dropna=True) > 8:
        nums = pd.to_numeric(series, errors="coerce")
        edges = np.unique(np.quantile(nums.dropna(), [0, 0.25, 0.5, 0.75, 1]))
        if edges.size < 3:
            return series.astype(str).to_numpy()
        bands = pd.cut(nums, edges, include_lowest=True, duplicates="drop")
        return bands.astype(str).to_numpy()
    return series.astype(str).to_numpy()


def _rates_at(labels, approved, y, group: str) -> tuple[float | None, float | None]:
    mask = np.asarray(labels).astype(str) == str(group)
    pos = mask & (y == 1)
    neg = mask & (y == 0)
    tpr = float(approved[pos].mean()) if pos.any() else None
    fpr = float(approved[neg].mean()) if neg.any() else None
    return tpr, fpr


def _rate(rows, group: str) -> float | None:
    for row in rows:
        if row["group"] == group:
            return row["rate"]
    return None


def _pair_gap(rows, left: str, right: str) -> float | None:
    a = _rate(rows, left)
    b = _rate(rows, right)
    if a is None or b is None:
        return None
    return float(a) - float(b)
