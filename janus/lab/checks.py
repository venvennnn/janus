"""Missingness, leakage, imbalance, and tiny groups. No callable model required."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from janus.lab.constants import TINY_GROUP
from janus.lab.stats import mann_whitney_auc
from janus.lab.text import fmt_pct
from janus.validation.calibration import calibration_bins
from janus.validation.leakage import leakage_flags


def run_checks(frame: pd.DataFrame, columns: list[dict], y: np.ndarray) -> dict[str, Any]:
    positive = float(np.mean(y))
    features = [
        column["name"]
        for column in columns
        if column["role"] not in {"target", "id", "drop"} and column["name"] in frame.columns
    ]
    numeric = [name for name in features if _numeric_fraction(frame[name]) >= 0.9]
    flags = leakage_flags(frame, numeric, y)
    for name in features:
        if name in numeric:
            continue
        auc = _categorical_auc(y, frame[name])
        if auc is not None and auc >= 0.98:
            flags.append(
                {
                    "id": "near_perfect_univariate",
                    "feature": name,
                    "status": "warn",
                    "univariate_auc": round(float(auc), 4),
                    "detail": "Near-perfect univariate relationship with the target.",
                }
            )
    missing = _missingness(frame, columns, features)
    tiny = _tiny(frame, columns)
    return {
        "status": "ok",
        "reason": None,
        "positive_rate": positive,
        "positive_rate_text": fmt_pct(positive),
        "imbalance": bool(positive < 0.1 or positive > 0.9),
        "leakage": flags,
        "missingness": missing,
        "tiny_groups": tiny,
        "n_rows": int(len(frame)),
    }


def run_calibration(y: np.ndarray, scores: np.ndarray | None, groups: list[dict], frame: pd.DataFrame, seed: int, n_boot: int) -> dict[str, Any]:
    del seed, n_boot
    if scores is None or not np.isfinite(scores).any():
        return {
            "status": "not_computed",
            "reason": "Calibration needs scores.",
            "ece": None,
            "brier": None,
            "ece_text": "not computed",
            "brier_text": "not computed",
            "groups": [],
        }
    mask = np.isfinite(scores)
    yy = y[mask].astype(int)
    pp = scores[mask].astype(float)
    bins = calibration_bins(yy, pp)
    brier = float(np.mean((pp - yy) ** 2))
    per_group = []
    for column in groups:
        if column.get("role") != "protected" or column["name"] not in frame.columns:
            continue
        labels = frame[column["name"]].astype(str).to_numpy()[mask]
        for label in sorted(set(labels.tolist())):
            chosen = labels == label
            if int(chosen.sum()) < TINY_GROUP or len(np.unique(yy[chosen])) < 1:
                per_group.append(
                    {
                        "column": column["name"],
                        "group": label,
                        "n": int(chosen.sum()),
                        "tiny": True,
                        "ranked": False,
                        "ece": None,
                        "brier": None,
                    }
                )
                continue
            block = calibration_bins(yy[chosen], pp[chosen])
            per_group.append(
                {
                    "column": column["name"],
                    "group": label,
                    "n": int(chosen.sum()),
                    "tiny": False,
                    "ranked": True,
                    "ece": block["ece"],
                    "brier": float(np.mean((pp[chosen] - yy[chosen]) ** 2)),
                    "bins": block["bins"],
                }
            )
    return {
        "status": "ok",
        "reason": None,
        "ece": bins["ece"],
        "brier": brier,
        "bins": bins["bins"],
        "ece_text": f"{bins['ece']}",
        "brier_text": f"{brier:.3f}",
        "groups": per_group,
        "method": bins["method_version"],
    }


def _numeric_fraction(series: pd.Series) -> float:
    nums = pd.to_numeric(series, errors="coerce")
    return float(nums.notna().mean()) if len(series) else 0.0


def _categorical_auc(y: np.ndarray, values: pd.Series) -> float | None:
    if values.nunique(dropna=True) < 2 or values.nunique(dropna=True) > 40:
        return None
    means = pd.Series(y).groupby(values.astype(str)).transform("mean")
    return mann_whitney_auc(y, means.to_numpy(dtype=float))


def _missingness(frame, columns, features: list[str]) -> list[dict]:
    findings = []
    protected = [column["name"] for column in columns if column["role"] == "protected" and column["name"] in frame.columns]
    for group_name in protected:
        labels = frame[group_name].astype(str)
        for feature in features:
            if feature == group_name:
                continue
            missing = frame[feature].isna()
            rates = []
            for label, index in labels.groupby(labels).groups.items():
                n = len(index)
                if n < TINY_GROUP:
                    continue
                rate = float(missing.loc[index].mean())
                rates.append((str(label), n, rate))
            if len(rates) < 2:
                continue
            rates.sort(key=lambda item: item[2])
            gap = rates[-1][2] - rates[0][2]
            if gap >= 0.1:
                findings.append(
                    {
                        "group_column": group_name,
                        "feature": feature,
                        "low_group": rates[0][0],
                        "high_group": rates[-1][0],
                        "gap": gap,
                        "gap_text": fmt_pct(gap),
                    }
                )
    return findings


def _tiny(frame, columns) -> list[dict]:
    found = []
    for column in columns:
        if column["role"] not in {"protected", "possible_proxy"} or column["name"] not in frame.columns:
            continue
        counts = frame[column["name"]].astype(str).value_counts()
        for value, count in counts.items():
            if int(count) < TINY_GROUP:
                found.append(
                    {
                        "column": column["name"],
                        "group": str(value),
                        "n": int(count),
                        "ranked": False,
                    }
                )
    return found
