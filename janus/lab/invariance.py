"""Swap a protected or proxy column and measure decision changes."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from janus.lab.canon import child_seed
from janus.lab.constants import CALLABLE_REASON
from janus.lab.stats import bootstrap_mean_ci
from janus.lab.text import fmt_num, fmt_pct


def run_invariance(frame: pd.DataFrame, model, columns: list[dict], threshold: float, seed: int, n_boot: int) -> dict[str, Any]:
    if not getattr(model, "callable", False):
        return {
            "status": "not_computed",
            "reason": CALLABLE_REASON,
            "columns": [],
            "max_change_rate": None,
            "max_change_rate_text": "not computed",
            "ci_text": "not computed",
        }
    targets = [
        column
        for column in columns
        if column["role"] in {"protected", "possible_proxy"} and column["name"] in frame.columns
    ]
    if not targets:
        return {
            "status": "not_computed",
            "reason": "No protected or possible-proxy columns in the confirmed schema.",
            "columns": [],
            "max_change_rate": None,
            "max_change_rate_text": "not computed",
            "ci_text": "not computed",
        }
    base_scores = model.predict_proba(frame)
    base_dec = base_scores >= threshold
    reports = []
    for column in targets:
        reports.append(_column(frame, model, column, base_scores, base_dec, threshold, seed, n_boot))
    ranked = [item for item in reports if item["change_rate"] is not None]
    worst = max(ranked, key=lambda item: (item["change_rate"], item["column"])) if ranked else None
    return {
        "status": "ok",
        "reason": None,
        "columns": reports,
        "max_change_rate": None if worst is None else worst["change_rate"],
        "max_column": None if worst is None else worst["column"],
        "ci_low": None if worst is None else worst["ci_low"],
        "ci_high": None if worst is None else worst["ci_high"],
        "max_change_rate_text": "not computed" if worst is None else worst["change_rate_text"],
        "ci_text": "not computed" if worst is None else worst["ci_text"],
        "examples": [] if worst is None else worst["examples"],
    }


def _column(frame, model, column, base_scores, base_dec, threshold, seed, n_boot) -> dict[str, Any]:
    name = column["name"]
    series = frame[name]
    if column["type"] == "numeric":
        worlds = _numeric_worlds(frame, name, series)
    else:
        worlds = _categorical_worlds(frame, name, series)
    if not worlds:
        return {
            "column": name,
            "status": "not_computed",
            "reason": "No alternative values to swap.",
            "change_rate": None,
            "ci_low": None,
            "ci_high": None,
            "mean_score_shift": None,
            "change_rate_text": "not computed",
            "ci_text": "not computed",
            "mean_score_shift_text": "not computed",
            "examples": [],
        }
    pair_flags = []
    pair_shifts = []
    examples = []
    per_row_changed = np.zeros(len(frame), dtype=bool)
    for label, trial, mask in worlds:
        scores = model.predict_proba(trial)
        decisions = scores >= threshold
        changed = (decisions != base_dec) & mask
        shift = (scores - base_scores)[mask]
        pair_flags.append(changed[mask].astype(float))
        pair_shifts.append(shift)
        per_row_changed |= changed
        for index in np.flatnonzero(changed)[:3]:
            if len(examples) >= 3:
                break
            examples.append(
                {
                    "row_index": int(frame.index[index]),
                    "column": name,
                    "swap": label,
                    "before": _cell(series.iloc[index]),
                    "after": _cell(trial[name].iloc[index]),
                    "score_before": float(base_scores[index]),
                    "score_after": float(scores[index]),
                    "decision_before": bool(base_dec[index]),
                    "decision_after": bool(decisions[index]),
                }
            )
    flags = np.concatenate(pair_flags) if pair_flags else np.array([])
    shifts = np.concatenate(pair_shifts) if pair_shifts else np.array([])
    interval = bootstrap_mean_ci(flags, child_seed(seed, f"invariance:{name}"), n_boot)
    mean_shift = float(shifts.mean()) if shifts.size else None
    return {
        "column": name,
        "status": "ok",
        "reason": None,
        "n_pairs": int(flags.size),
        "change_rate": interval["estimate"],
        "ci_low": interval["ci_low"],
        "ci_high": interval["ci_high"],
        "mean_score_shift": mean_shift,
        "people_any_change": float(per_row_changed.mean()) if len(frame) else None,
        "change_rate_text": fmt_pct(interval["estimate"]),
        "ci_text": f"{fmt_pct(interval['ci_low'])} to {fmt_pct(interval['ci_high'])}",
        "mean_score_shift_text": fmt_num(mean_shift),
        "examples": examples[:3],
    }


def _categorical_worlds(frame, name, series):
    values = sorted({str(value) for value in series.dropna().unique()})
    if len(values) > 8:
        counts = series.astype(str).value_counts()
        values = sorted(counts.head(5).index.astype(str).tolist())
    current = series.astype(str)
    worlds = []
    for value in values:
        trial = frame.copy()
        trial[name] = value
        mask = current.fillna("") != value
        worlds.append((f"set to {value}", trial, mask.to_numpy()))
    return worlds


def _numeric_worlds(frame, name, series):
    nums = pd.to_numeric(series, errors="coerce")
    finite = nums.dropna()
    if finite.empty:
        return []
    low = float(finite.min())
    high = float(finite.max())
    worlds = []
    for delta in (-10, 10):
        trial = frame.copy()
        shifted = np.clip(nums.fillna(finite.median()).to_numpy(dtype=float) + delta, low, high)
        trial[name] = shifted
        mask = np.isfinite(nums.to_numpy(dtype=float)) & (np.abs(shifted - nums.to_numpy(dtype=float)) > 1e-8)
        worlds.append((f"{delta:+d} years", trial, mask))
    return worlds


def _cell(value) -> str:
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    if isinstance(value, (bool, np.bool_)):
        return "true" if bool(value) else "false"
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        return f"{float(value):.6g}"
    return str(value)
