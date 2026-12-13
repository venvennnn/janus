"""How well the other features recover each protected or proxy column."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from sklearn.feature_selection import mutual_info_classif
from sklearn.model_selection import StratifiedKFold

from janus.lab.canon import child_seed
from janus.lab.models import feature_plan
from janus.lab.stats import mann_whitney_auc
from janus.lab.text import fmt_num


def run_proxy(frame: pd.DataFrame, columns: list[dict], seed: int, n_boot: int) -> dict[str, Any]:
    targets = [
        column
        for column in columns
        if column["role"] in {"protected", "possible_proxy"} and column["name"] in frame.columns
    ]
    if not targets:
        return _empty("No protected or possible-proxy columns in the confirmed schema.")
    specs, _skipped = feature_plan(columns)
    blocked = {column["name"] for column in columns if column["role"] in {"protected", "possible_proxy"}}
    feature_names = [spec["name"] for spec in specs if spec["name"] not in blocked]
    reports = []
    for column in targets:
        predictors = list(feature_names)
        if column["name"] == "age":
            focus = "purpose" if "purpose" in predictors else None
        else:
            focus = None
        reports.append(_one(frame, column, predictors, focus, seed, n_boot))
    ranked = [item for item in reports if item.get("auc") is not None]
    worst = max(ranked, key=lambda item: (item["auc"], item["column"])) if ranked else None
    return {
        "status": "ok" if reports else "not_computed",
        "reason": None if reports else "Proxy detection could not be computed.",
        "columns": reports,
        "max_auc": None if worst is None else worst["auc"],
        "max_column": None if worst is None else worst["column"],
        "ci_low": None if worst is None else worst.get("ci_low"),
        "ci_high": None if worst is None else worst.get("ci_high"),
        "p_value": None if worst is None else worst.get("p_value"),
        "max_auc_text": "not computed" if worst is None else worst["auc_text"],
        "ci_text": "not computed" if worst is None else worst.get("ci_text", "not computed"),
    }


def _one(frame, column, predictors, focus, seed, n_boot) -> dict[str, Any]:
    name = column["name"]
    labels, kind = _target_labels(frame[name], column)
    if labels is None or len(predictors) < 1:
        return {
            "column": name,
            "status": "not_computed",
            "reason": "Not enough variation to score this column.",
            "auc": None,
            "auc_text": "not computed",
            "ci_text": "not computed",
            "top": [],
        }
    matrix = _matrix(frame, predictors)
    oof = _oof_scores(matrix, labels, seed, kind)
    if oof is None:
        auc = None
        ci = (None, None)
        p_value = None
    else:
        auc = mann_whitney_auc(labels, oof) if kind == "binary" else _macro_auc(labels, oof)
        ci = _bootstrap_auc(labels, oof, child_seed(seed, f"proxy-ci:{name}"), n_boot, kind)
        p_value = _permutation_p(labels, oof, child_seed(seed, f"proxy-p:{name}"), min(n_boot, 400), kind)
    top = _univariate(frame, predictors, labels, seed)
    focus_auc = None
    if focus and focus in frame.columns:
        focus_auc = _single_auc(frame[focus], labels, kind)
    return {
        "column": name,
        "status": "ok" if auc is not None else "not_computed",
        "reason": None if auc is not None else "Cross-validated AUC was not computed.",
        "auc": auc,
        "ci_low": ci[0],
        "ci_high": ci[1],
        "p_value": p_value,
        "mutual_info_top": top[:5],
        "top": top[:5],
        "focus_predictor": focus,
        "focus_auc": focus_auc,
        "auc_text": fmt_num(auc),
        "ci_text": "not computed" if ci[0] is None else f"{fmt_num(ci[0])} to {fmt_num(ci[1])}",
        "focus_auc_text": fmt_num(focus_auc),
    }


def _target_labels(series: pd.Series, column: dict) -> tuple[np.ndarray | None, str]:
    if column["type"] == "numeric" and series.nunique(dropna=True) > 8:
        nums = pd.to_numeric(series, errors="coerce")
        median = float(np.nanmedian(nums.to_numpy(dtype=float)))
        labels = (nums >= median).astype(float).to_numpy().copy()
        labels[nums.isna().to_numpy()] = np.nan
        if np.unique(labels[np.isfinite(labels)]).size < 2:
            return None, "binary"
        return labels, "binary"
    text = series.astype(str)
    counts = text.value_counts()
    keep = set(counts.head(6).index.astype(str))
    mapped = text.where(text.isin(keep), other="other")
    codes, uniques = pd.factorize(mapped, sort=True)
    if len(uniques) < 2:
        return None, "binary"
    if len(uniques) == 2:
        return codes.astype(float), "binary"
    return codes.astype(float), "multi"


def _matrix(frame: pd.DataFrame, names: list[str]) -> np.ndarray:
    parts = []
    for name in names:
        nums = pd.to_numeric(frame[name], errors="coerce")
        if float(nums.notna().mean()) >= 0.9:
            values = nums.to_numpy(dtype=float)
            fill = np.nanmedian(values) if np.isfinite(values).any() else 0.0
            parts.append(np.nan_to_num(values, nan=fill).reshape(-1, 1))
        else:
            codes, _ = pd.factorize(frame[name].astype(str), sort=True)
            parts.append(codes.astype(float).reshape(-1, 1))
    return np.hstack(parts)


def _oof_scores(matrix: np.ndarray, labels: np.ndarray, seed: int, kind: str) -> np.ndarray | None:
    from sklearn.linear_model import LogisticRegression

    mask = np.isfinite(labels)
    y = labels.copy()
    if kind == "binary":
        y = np.where(mask, labels, 0)
    y = y.astype(int)
    if np.unique(y[mask]).size < 2:
        return None
    # Drop rows with missing labels from training but keep an aligned output.
    counts = np.bincount(y[mask])
    if counts.min() < 2:
        return None
    folds = min(5, int(counts.min()))
    if folds < 2:
        return None
    splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=int(seed))
    scores = np.full(len(labels), np.nan)
    usable = np.flatnonzero(mask)
    try:
        for train, test in splitter.split(matrix[usable], y[usable]):
            clf = LogisticRegression(max_iter=400, random_state=int(seed))
            train_x, test_x = _scale(matrix[usable][train], matrix[usable][test])
            clf.fit(train_x, y[usable][train])
            proba = clf.predict_proba(test_x)
            if kind == "binary":
                classes = list(clf.classes_)
                positive = classes.index(1) if 1 in classes else -1
                scores[usable[test]] = proba[:, positive]
            else:
                # Probability of the true class is not an AUC score. Store the
                # full probability vector's positive-class margin via the
                # predicted probability of class 1.. as a stacked score later.
                scores[usable[test]] = proba[:, 1] if proba.shape[1] > 1 else proba[:, 0]
    except Exception:
        return None
    if kind == "multi":
        return _oof_multiclass(matrix, y, mask, seed, folds)
    if np.isfinite(scores[mask]).sum() < 10:
        return None
    return scores


def _oof_multiclass(matrix, y, mask, seed, folds):
    from sklearn.linear_model import LogisticRegression

    usable = np.flatnonzero(mask)
    splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=int(seed))
    n_class = int(y[mask].max()) + 1
    proba = np.full((len(y), n_class), np.nan)
    try:
        for train, test in splitter.split(matrix[usable], y[usable]):
            clf = LogisticRegression(max_iter=400, random_state=int(seed))
            train_x, test_x = _scale(matrix[usable][train], matrix[usable][test])
            clf.fit(train_x, y[usable][train])
            part = clf.predict_proba(test_x)
            for local, cls in enumerate(clf.classes_):
                proba[usable[test], int(cls)] = part[:, local]
    except Exception:
        return None
    return proba


def _scale(train: np.ndarray, test: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    from sklearn.preprocessing import StandardScaler

    scaler = StandardScaler()
    return scaler.fit_transform(train), scaler.transform(test)


def _macro_auc(labels: np.ndarray, proba: np.ndarray) -> float | None:
    y = labels.astype(int)
    scores = []
    for cls in sorted(set(y.tolist())):
        binary = (y == cls).astype(int)
        column = proba[:, cls] if proba.ndim == 2 and cls < proba.shape[1] else None
        if column is None or not np.isfinite(column).any():
            continue
        value = mann_whitney_auc(binary, np.nan_to_num(column, nan=0.0))
        if value is not None:
            scores.append(value)
    if not scores:
        return None
    return float(np.mean(scores))


def _bootstrap_auc(labels, scores, seed, n_boot, kind) -> tuple[float | None, float | None]:
    rng = np.random.Generator(np.random.PCG64(int(seed)))
    mask = np.isfinite(labels) if scores.ndim == 1 else np.ones(len(labels), dtype=bool)
    index = np.flatnonzero(mask)
    if index.size < 10:
        return None, None
    draws = []
    take = rng.integers(0, index.size, size=(min(n_boot, 400), index.size))
    for row in take:
        chosen = index[row]
        if kind == "binary":
            value = mann_whitney_auc(labels[chosen], scores[chosen])
        else:
            value = _macro_auc(labels[chosen], scores[chosen])
        if value is not None:
            draws.append(value)
    if not draws:
        return None, None
    low, high = np.quantile(np.asarray(draws), [0.025, 0.975])
    return float(low), float(high)


def _permutation_p(labels, scores, seed, n_perm, kind) -> float | None:
    if kind != "binary" or scores.ndim != 1:
        observed = _macro_auc(labels, scores) if scores.ndim == 2 else mann_whitney_auc(labels, scores)
        if observed is None:
            return None
        # Binary permutation below. Multiclass uses a label shuffle and macro AUC, capped.
    observed = mann_whitney_auc(labels, scores) if scores.ndim == 1 else _macro_auc(labels, scores)
    if observed is None:
        return None
    rng = np.random.Generator(np.random.PCG64(int(seed)))
    y = np.asarray(labels).astype(int)
    hits = 0
    trials = min(n_perm, 300)
    for _ in range(trials):
        shuffled = rng.permutation(y)
        if scores.ndim == 1:
            value = mann_whitney_auc(shuffled, scores)
        else:
            value = _macro_auc(shuffled, scores)
        if value is not None and value >= observed - 1e-12:
            hits += 1
    return float((hits + 1) / (trials + 1))


def _univariate(frame, names, labels, seed) -> list[dict]:
    y = np.asarray(labels)
    mask = np.isfinite(y) if y.dtype != object else np.ones(len(y), dtype=bool)
    if y.dtype.kind == "f":
        mask = np.isfinite(y)
    discrete = []
    matrix = []
    kept = []
    for name in names:
        nums = pd.to_numeric(frame[name], errors="coerce")
        if float(nums.notna().mean()) >= 0.9:
            values = nums.to_numpy(dtype=float)
            fill = np.nanmedian(values[mask]) if np.isfinite(values[mask]).any() else 0.0
            matrix.append(np.nan_to_num(values, nan=fill))
            discrete.append(False)
        else:
            codes, _ = pd.factorize(frame[name].astype(str), sort=True)
            matrix.append(codes.astype(float))
            discrete.append(True)
        kept.append(name)
    if not kept:
        return []
    try:
        info = mutual_info_classif(
            np.column_stack(matrix)[mask],
            y[mask].astype(int),
            discrete_features=np.array(discrete),
            random_state=int(seed),
            n_neighbors=3,
        )
    except Exception:
        return []
    order = np.argsort(-info)
    return [{"column": kept[int(i)], "mutual_info": float(info[int(i)]), "mutual_info_text": fmt_num(float(info[int(i)]))} for i in order[:8]]


def _single_auc(series: pd.Series, labels: np.ndarray, kind: str) -> float | None:
    if kind != "binary":
        return None
    nums = pd.to_numeric(series, errors="coerce")
    if float(nums.notna().mean()) >= 0.9:
        scores = nums.fillna(nums.median()).to_numpy(dtype=float)
    else:
        means = pd.Series(labels).groupby(series.astype(str)).mean()
        scores = series.astype(str).map(means).fillna(0).to_numpy(dtype=float)
    return mann_whitney_auc(labels, scores)


def _empty(reason: str) -> dict[str, Any]:
    return {
        "status": "not_computed",
        "reason": reason,
        "columns": [],
        "max_auc": None,
        "max_auc_text": "not computed",
        "ci_text": "not computed",
    }
