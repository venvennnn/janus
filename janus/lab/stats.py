"""Bootstrap intervals, rate comparisons, and Benjamini–Hochberg.

Point estimates are the full-sample formulas. Intervals resample with a seeded generator.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from janus.lab.canon import child_seed


def bootstrap_mean_ci(
    values: np.ndarray,
    seed: int,
    n_boot: int = 1000,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Percentile interval of the sample mean.

    The generator's first draw is `integers(0, n, size=(n_boot, n))`.
    """
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    n = int(x.size)
    if n == 0:
        return {"estimate": None, "ci_low": None, "ci_high": None, "n": 0}
    point = float(x.mean())
    if n == 1 or n_boot < 1:
        return {"estimate": point, "ci_low": point, "ci_high": point, "n": n}
    rng = np.random.Generator(np.random.PCG64(int(seed)))
    idx = rng.integers(0, n, size=(int(n_boot), n))
    means = x[idx].mean(axis=1)
    low, high = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return {"estimate": point, "ci_low": float(low), "ci_high": float(high), "n": n}


def benjamini_hochberg(p_values: list[float | None]) -> list[float | None]:
    """Adjusted p-values. None stays None and does not count toward m."""
    indexed = [
        (i, float(p))
        for i, p in enumerate(p_values)
        if p is not None and np.isfinite(p)
    ]
    out: list[float | None] = [None] * len(p_values)
    m = len(indexed)
    if m == 0:
        return out
    indexed.sort(key=lambda item: (item[1], item[0]))
    adjusted = [indexed[rank - 1][1] * m / rank for rank in range(1, m + 1)]
    for pos in range(m - 2, -1, -1):
        adjusted[pos] = min(adjusted[pos], adjusted[pos + 1])
    for (index, _), value in zip(indexed, adjusted):
        out[index] = min(1.0, float(value))
    return out


def group_rates(flags: np.ndarray, groups: np.ndarray) -> list[dict[str, Any]]:
    flags = np.asarray(flags, dtype=float)
    labels = np.asarray(["" if _missing(g) else str(g) for g in groups])
    rows = []
    for label in sorted(set(labels.tolist())):
        mask = labels == label
        n = int(mask.sum())
        rate = float(flags[mask].mean()) if n else None
        rows.append({"group": label or "(missing)", "n": n, "rate": rate})
    return rows


def disparate_impact(rows: list[dict[str, Any]], min_n: int = 1) -> dict[str, Any] | None:
    """Minimum approval rate divided by the highest approval rate.

    The reference group is the eligible group with the highest rate.
    Ties break toward the larger group, then the group name.
    """
    eligible = [row for row in rows if row["n"] >= min_n and row["rate"] is not None]
    if len(eligible) < 2:
        return None
    reference = max(eligible, key=lambda row: (row["rate"], row["n"], row["group"]))
    comparisons = []
    for row in eligible:
        if row["group"] == reference["group"]:
            continue
        ratio = None if reference["rate"] == 0 else float(row["rate"]) / float(reference["rate"])
        comparisons.append(
            {
                "group": row["group"],
                "n": row["n"],
                "rate": row["rate"],
                "reference": reference["group"],
                "ratio": ratio,
                "difference": float(row["rate"]) - float(reference["rate"]),
            }
        )
    ratios = [item["ratio"] for item in comparisons if item["ratio"] is not None]
    return {
        "reference": reference["group"],
        "reference_rate": reference["rate"],
        "reference_n": reference["n"],
        "comparisons": comparisons,
        "min_ratio": None if not ratios else float(min(ratios)),
    }


def rate_ratio_ci(
    flags: np.ndarray,
    groups: np.ndarray,
    left: str,
    right: str,
    seed: int,
    n_boot: int = 1000,
) -> dict[str, Any]:
    """left rate divided by right rate, with a stratified percentile interval.

    The pair is fixed from the full sample. A draw with a zero reference rate is dropped.
    """
    flags = np.asarray(flags, dtype=float)
    labels = np.asarray([str(g) for g in groups])
    a = flags[labels == left]
    b = flags[labels == right]
    if a.size == 0 or b.size == 0 or float(b.mean()) == 0:
        return {"estimate": None, "ci_low": None, "ci_high": None, "n_left": int(a.size), "n_right": int(b.size)}
    estimate = float(a.mean() / b.mean())
    rng = np.random.Generator(np.random.PCG64(child_seed(seed, f"ratio:{left}:{right}")))
    ia = rng.integers(0, a.size, size=(int(n_boot), a.size))
    ib = rng.integers(0, b.size, size=(int(n_boot), b.size))
    denom = b[ib].mean(axis=1)
    numer = a[ia].mean(axis=1)
    ok = denom > 0
    ratios = numer[ok] / denom[ok]
    if ratios.size == 0:
        return {"estimate": estimate, "ci_low": None, "ci_high": None, "n_left": int(a.size), "n_right": int(b.size)}
    low, high = np.quantile(ratios, [0.025, 0.975])
    return {
        "estimate": estimate,
        "ci_low": float(low),
        "ci_high": float(high),
        "n_left": int(a.size),
        "n_right": int(b.size),
    }


def rate_difference_test(
    flags: np.ndarray,
    groups: np.ndarray,
    left: str,
    right: str,
    seed: int,
    n_boot: int = 1000,
) -> dict[str, Any]:
    """Difference left − right, stratified bootstrap CI, permutation p-value."""
    flags = np.asarray(flags, dtype=float)
    labels = np.asarray([str(g) for g in groups])
    a = flags[labels == left]
    b = flags[labels == right]
    if a.size == 0 or b.size == 0:
        return {"estimate": None, "ci_low": None, "ci_high": None, "p_value": None, "n_left": int(a.size), "n_right": int(b.size)}
    estimate = float(a.mean() - b.mean())
    rng = np.random.Generator(np.random.PCG64(child_seed(seed, f"diff:{left}:{right}")))
    ia = rng.integers(0, a.size, size=(n_boot, a.size))
    ib = rng.integers(0, b.size, size=(n_boot, b.size))
    diffs = a[ia].mean(axis=1) - b[ib].mean(axis=1)
    low, high = np.quantile(diffs, [0.025, 0.975])
    pooled = np.concatenate([a, b])
    tiles = np.broadcast_to(pooled, (n_boot, pooled.size)).copy()
    permuted = rng.permuted(tiles, axis=1)
    null = np.abs(permuted[:, : a.size].mean(axis=1) - permuted[:, a.size :].mean(axis=1))
    p_value = float((np.sum(null >= abs(estimate) - 1e-15) + 1) / (n_boot + 1))
    return {
        "estimate": estimate,
        "ci_low": float(low),
        "ci_high": float(high),
        "p_value": p_value,
        "n_left": int(a.size),
        "n_right": int(b.size),
    }


def mann_whitney_auc(labels: np.ndarray, scores: np.ndarray) -> float | None:
    """AUC via average ranks. labels are 1 for the positive class."""
    y = np.asarray(labels).astype(int)
    s = np.asarray(scores, dtype=float)
    mask = np.isfinite(s)
    y = y[mask]
    s = s[mask]
    n_pos = int((y == 1).sum())
    n_neg = int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return None
    order = np.argsort(s, kind="mergesort")
    ranks = np.empty(s.size, dtype=float)
    sorted_scores = s[order]
    start = 0
    while start < s.size:
        end = start + 1
        while end < s.size and sorted_scores[end] == sorted_scores[start]:
            end += 1
        average = (start + 1 + end) / 2
        ranks[order[start:end]] = average
        start = end
    sum_pos = float(ranks[y == 1].sum())
    return (sum_pos - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def _missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        if value != value:
            return True
    except Exception:
        return False
    return False
