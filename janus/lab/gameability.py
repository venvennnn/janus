"""Cheapest plausible change on actionable columns that flips a rejection."""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable

import numpy as np
import pandas as pd

from janus.lab.canon import child_seed
from janus.lab.constants import CALLABLE_REASON, COST_UNITS, GAMEABILITY_SAMPLE
from janus.lab.errors import RunCancelled
from janus.lab.stats import bootstrap_mean_ci
from janus.lab.text import fmt_num, fmt_pct


def run_gameability(
    frame: pd.DataFrame,
    model,
    columns: list[dict],
    threshold: float,
    seed: int,
    n_boot: int,
    recipes: list[dict],
    on_step: Callable[[], None] | None = None,
) -> dict[str, Any]:
    if not getattr(model, "callable", False):
        return _empty(CALLABLE_REASON)
    actionable = [
        column
        for column in columns
        if column["role"] == "actionable" and column["name"] in frame.columns and column["type"] not in {"free_text", "id", "date"}
    ]
    if not actionable:
        return _empty("No actionable columns in the confirmed schema.")
    scores = model.predict_proba(frame)
    rejected = np.flatnonzero(scores < threshold)
    if rejected.size == 0:
        return _empty("No rejected rows at this threshold.", status="ok")
    rng = np.random.Generator(np.random.PCG64(child_seed(seed, "gameability-sample")))
    rejected = np.sort(rejected)
    take = min(GAMEABILITY_SAMPLE, int(rejected.size))
    chosen = np.sort(rng.choice(rejected, size=take, replace=False))
    sample = frame.iloc[chosen].reset_index(drop=True)
    origin = frame.index.to_numpy()[chosen]
    score_before = scores[chosen]
    cat_names = [column["name"] for column in actionable if column["type"] != "numeric"]
    observed = _observed(frame, cat_names)
    levels = {column["name"]: _levels(frame[column["name"]]) for column in actionable if column["type"] != "numeric"}

    current = sample.copy()
    for column in actionable:
        if column["type"] == "numeric":
            current[column["name"]] = pd.to_numeric(current[column["name"]], errors="coerce").astype(float)
    flipped = np.zeros(take, dtype=bool)
    cost = np.zeros(take, dtype=float)
    used: list[list[str]] = [[] for _ in range(take)]
    blocked = 0
    for _step in range(4):
        if on_step:
            on_step()
        active = np.flatnonzero(~flipped)
        if active.size == 0:
            break
        best_col = np.array([None] * take, dtype=object)
        best_new = np.empty(take, dtype=object)
        best_cost = np.full(take, np.inf)
        best_gain = np.full(take, -np.inf)
        best_flip = np.zeros(take, dtype=bool)
        found = False
        for column in actionable:
            proposals = _proposals(current[column["name"]].to_numpy(), column, levels.get(column["name"], []))
            unit = float(COST_UNITS.get(column.get("cost") or "medium", 3.0))
            for proposed in proposals:
                trial = current.copy()
                trial[column["name"]] = proposed
                plausible = _plausible(trial, cat_names, observed)
                use = plausible & (~flipped)
                if not use.any():
                    blocked += int((~plausible & ~flipped).sum())
                    continue
                trial_scores = model.predict_proba(trial)
                gain = trial_scores - score_before
                would = trial_scores >= threshold
                for index in np.flatnonzero(use):
                    better = False
                    if would[index] and not best_flip[index]:
                        better = True
                    elif bool(would[index]) == bool(best_flip[index]):
                        if unit < best_cost[index] - 1e-9 or (
                            abs(unit - best_cost[index]) <= 1e-9 and gain[index] > best_gain[index]
                        ):
                            better = True
                    if better and str(proposed[index]) != str(current[column["name"]].iloc[index]):
                        found = True
                        best_flip[index] = bool(would[index])
                        best_cost[index] = unit
                        best_gain[index] = float(gain[index])
                        best_col[index] = column["name"]
                        best_new[index] = proposed[index]
        if not found:
            break
        for index in active:
            if best_col[index] is None:
                continue
            current.iat[index, current.columns.get_loc(best_col[index])] = best_new[index]
            cost[index] += best_cost[index]
            if best_col[index] not in used[index]:
                used[index].append(best_col[index])
            if best_flip[index]:
                flipped[index] = True
        score_before = model.predict_proba(current)

    final_scores = model.predict_proba(current)
    initial_scores = scores[chosen]
    indicator = flipped.astype(float)
    interval = bootstrap_mean_ci(indicator, child_seed(seed, "gameability-ci"), n_boot)
    flipped_cost = cost[flipped]
    field_counts = np.array([len(fields) for fields, flag in zip(used, flipped) if flag], dtype=float)
    combos = Counter(tuple(sorted(fields)) for fields, flag in zip(used, flipped) if flag and fields)
    examples = []
    for index in np.flatnonzero(flipped)[:3]:
        fields = used[index]
        examples.append(
            {
                "row_index": int(origin[index]),
                "fields": fields,
                "before": {name: _cell(sample.iloc[index][name]) for name in fields},
                "after": {name: _cell(current.iloc[index][name]) for name in fields},
                "cost": float(cost[index]),
                "score_before": float(initial_scores[index]),
                "score_after": float(final_scores[index]),
            }
        )
    evaluated = _evaluate_recipes(
        sample, model, actionable, levels, cat_names, observed, threshold, recipes, initial_scores
    )
    rate = float(indicator.mean())
    return {
        "status": "ok",
        "reason": None,
        "n_rejected": int(rejected.size),
        "n_sampled": int(take),
        "n_flipped": int(flipped.sum()),
        "flip_rate": rate,
        "ci_low": interval["ci_low"],
        "ci_high": interval["ci_high"],
        "median_cost": None if flipped_cost.size == 0 else float(np.median(flipped_cost)),
        "median_fields_changed": None if field_counts.size == 0 else float(np.median(field_counts)),
        "most_common": [
            {"fields": list(fields), "n": int(count)}
            for fields, count in combos.most_common(5)
        ],
        "recipes": evaluated,
        "examples": examples,
        "plausibility_blocked": int(blocked),
        "flip_rate_text": fmt_pct(rate),
        "ci_text": f"{fmt_pct(interval['ci_low'])} to {fmt_pct(interval['ci_high'])}",
        "median_cost_text": fmt_num(None if flipped_cost.size == 0 else float(np.median(flipped_cost))),
        "method": "greedy search on actionable columns, joint support of changed categories",
    }


def _evaluate_recipes(sample, model, actionable, levels, cat_names, observed, threshold, recipes, initial_scores):
    by_name = {column["name"]: column for column in actionable}
    base_rejected = initial_scores < threshold
    out = []
    for recipe in recipes:
        names = [name for name in recipe.get("columns") or [] if name in by_name]
        if not names:
            continue
        trial = sample.copy()
        for name in names:
            column = by_name[name]
            proposals = _proposals(trial[name].to_numpy(), column, levels.get(name, []))
            best = None
            best_flips = -1
            for proposed in proposals:
                candidate = trial.copy()
                candidate[name] = proposed
                plausible = _plausible(candidate, cat_names, observed)
                candidate_scores = model.predict_proba(candidate)
                # Rows that fail the support check keep their previous value.
                applied = trial[name].to_numpy().copy()
                proposed_arr = np.asarray(proposed, dtype=object)
                for index in range(len(trial)):
                    if plausible[index]:
                        applied[index] = proposed_arr[index]
                candidate = trial.copy()
                candidate[name] = applied
                scores = model.predict_proba(candidate)
                flips = int(((scores >= threshold) & base_rejected).sum())
                if flips > best_flips:
                    best_flips = flips
                    best = candidate
                    candidate_scores = scores
            if best is not None:
                trial = best
        scores = model.predict_proba(trial)
        flips = int(((scores >= threshold) & base_rejected).sum())
        n = int(base_rejected.sum()) or 1
        out.append(
            {
                "id": recipe.get("id"),
                "description": recipe.get("description"),
                "columns": names,
                "n_flipped": flips,
                "flip_rate": flips / n,
                "flip_rate_text": fmt_pct(flips / n),
            }
        )
    return out


def _proposals(values: np.ndarray, column: dict, levels: list[str]) -> list[np.ndarray]:
    if column["type"] == "numeric":
        return _numeric_proposals(values, column)
    current = np.array(["" if _na(value) else str(value) for value in values], dtype=object)
    proposals = []
    for level in levels:
        if np.any(current != level):
            proposals.append(np.full(current.shape, level, dtype=object))
    return proposals


def _numeric_proposals(values: np.ndarray, column: dict) -> list[np.ndarray]:
    arr = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    finite = arr[np.isfinite(arr)]
    low = column.get("range_low")
    high = column.get("range_high")
    if low is None or high is None:
        if finite.size == 0:
            return []
        low = float(np.quantile(finite, 0.01))
        high = float(np.quantile(finite, 0.99))
    low = float(low)
    high = float(high)
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        return []
    step = (high - low) * 0.25
    direction = column.get("direction") or "either"
    signs = [1.0] if direction == "up" else [-1.0] if direction == "down" else [1.0, -1.0]
    proposals = []
    for sign in signs:
        moved = np.clip(np.where(np.isfinite(arr), arr + sign * step, arr), low, high)
        if np.any(np.abs(moved - np.nan_to_num(arr)) > 1e-8):
            proposals.append(moved)
    return proposals


def _observed(frame: pd.DataFrame, names: list[str]) -> set[tuple]:
    if not names:
        return set()
    table = frame[names].astype(str)
    return set(map(tuple, table.itertuples(index=False, name=None)))


def _plausible(trial: pd.DataFrame, names: list[str], observed: set[tuple]) -> np.ndarray:
    if not names:
        return np.ones(len(trial), dtype=bool)
    tuples = list(map(tuple, trial[names].astype(str).itertuples(index=False, name=None)))
    return np.array([item in observed for item in tuples], dtype=bool)


def _levels(series: pd.Series) -> list[str]:
    return sorted({str(value) for value in series.dropna().unique()})


def _cell(value: Any) -> str:
    if _na(value):
        return ""
    if isinstance(value, (bool, np.bool_)):
        return "true" if bool(value) else "false"
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        return f"{float(value):.6g}"
    return str(value)


def _na(value: Any) -> bool:
    try:
        return bool(pd.isna(value))
    except Exception:
        return False


def _empty(reason: str, status: str = "not_computed") -> dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "n_rejected": 0,
        "n_sampled": 0,
        "n_flipped": 0,
        "flip_rate": None if status != "ok" else 0.0,
        "ci_low": None,
        "ci_high": None,
        "median_cost": None,
        "median_fields_changed": None,
        "most_common": [],
        "recipes": [],
        "examples": [],
        "plausibility_blocked": 0,
        "flip_rate_text": "not computed" if status != "ok" else fmt_pct(0.0),
        "ci_text": "not computed",
        "median_cost_text": "not computed",
        "method": "greedy search on actionable columns, joint support of changed categories",
    }


def _check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise RunCancelled()
