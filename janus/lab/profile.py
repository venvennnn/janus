"""Column profiles from the uploaded table. No model scores here."""

from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd

from janus.lab.pii import flag_pii

_ID_NAME = re.compile(r"(^|_)(id|uuid|guid)($|_)", re.I)


def profile_frame(frame: pd.DataFrame) -> dict:
    columns = []
    dropped = []
    for name in frame.columns:
        series = frame[name]
        inferred = infer_type(str(name), series)
        record = _summarise(str(name), series, inferred)
        pii = flag_pii(str(name), series)
        record["pii"] = pii
        if pii:
            dropped.append(pii)
            record["examples"] = []
            record["top"] = []
        columns.append(record)
    return {
        "n_rows": int(len(frame)),
        "n_columns": int(frame.shape[1]),
        "columns": columns,
        "dropped_pii": dropped,
        "id_columns": [col["name"] for col in columns if col["id_like"]],
        "constant_columns": [col["name"] for col in columns if col["constant"]],
    }


def infer_type(name: str, values: pd.Series) -> str:
    clean = values.dropna()
    if clean.empty:
        return "categorical"
    as_num = pd.to_numeric(clean, errors="coerce")
    numeric_frac = float(as_num.notna().mean())
    nunique = int(clean.nunique())
    n = int(len(values))
    if _ID_NAME.search(name) and nunique / max(n, 1) >= 0.9:
        return "id"
    if numeric_frac >= 0.9:
        uniq = {float(v) for v in as_num.dropna().unique()}
        if uniq <= {0.0, 1.0}:
            return "boolean"
        return "numeric"
    if nunique / max(n, 1) >= 0.98 and numeric_frac < 0.9:
        return "id"
    lowered = name.lower()
    if "date" in lowered or "timestamp" in lowered:
        parsed = pd.to_datetime(clean.astype(str), errors="coerce")
        if float(parsed.notna().mean()) >= 0.8:
            return "date"
    text_len = float(clean.astype(str).str.len().mean())
    if text_len >= 40 and nunique / max(int(len(clean)), 1) >= 0.5:
        return "free_text"
    return "categorical"


def agent_examples(record: dict) -> list:
    """At most five anonymised examples. Numerics are quantiles, not raw rows."""
    if record.get("pii"):
        return []
    if record["type"] in {"numeric", "boolean"}:
        stats = record.get("stats") or {}
        values = [stats.get(key) for key in ("min", "p25", "p50", "p75", "max")]
        return [value for value in values if value is not None]
    top = record.get("top") or []
    return [item["value"] for item in top[:5]]


def _summarise(name: str, values: pd.Series, inferred: str) -> dict:
    n = int(len(values))
    missing = int(values.isna().sum())
    clean = values.dropna()
    nunique = int(clean.nunique()) if len(clean) else 0
    constant = nunique <= 1
    id_like = inferred == "id" or (n > 0 and nunique / n >= 0.98 and inferred != "numeric")
    record: dict = {
        "name": name,
        "type": inferred,
        "missing_n": missing,
        "missing_rate": _round(missing / n if n else 0.0),
        "n_unique": nunique,
        "constant": bool(constant),
        "id_like": bool(id_like),
        "stats": {},
        "top": [],
        "spark": [],
        "examples": [],
    }
    if inferred in {"numeric", "boolean"}:
        nums = pd.to_numeric(clean, errors="coerce").dropna().to_numpy(dtype=float)
        if nums.size:
            qs = np.quantile(nums, [0, 0.01, 0.25, 0.5, 0.75, 0.99, 1])
            record["stats"] = {
                "min": _round(float(qs[0])),
                "p01": _round(float(qs[1])),
                "p25": _round(float(qs[2])),
                "p50": _round(float(qs[3])),
                "p75": _round(float(qs[4])),
                "p99": _round(float(qs[5])),
                "max": _round(float(qs[6])),
            }
            counts, _edges = np.histogram(nums, bins=12)
            record["spark"] = [int(c) for c in counts]
    else:
        text = clean.astype(str)
        counts = text.value_counts()
        total = int(counts.sum()) or 1
        top = []
        for value, count in counts.head(8).items():
            top.append({"value": str(value), "n": int(count), "share": _round(float(count) / total)})
        record["top"] = top
        record["spark"] = [item["n"] for item in top]
    record["examples"] = agent_examples(record)
    return record


def _round(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    if value == 0:
        return 0.0
    return round(float(value), 6)
