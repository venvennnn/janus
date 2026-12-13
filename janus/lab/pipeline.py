"""Default crash test: accept the draft schema and train the reference model."""

from __future__ import annotations

import pandas as pd

from janus.lab.agents import enrich_schema, plan_hypotheses
from janus.lab.battery import run_battery
from janus.lab.constants import N_BOOT, REFERENCE_LABEL
from janus.lab.profile import profile_frame
from janus.lab.schema import apply_target, draft_columns


def run_default(frame: pd.DataFrame, file_hash: str, seed: int, n_boot: int = N_BOOT) -> dict:
    profile = profile_frame(frame)
    columns, meta = draft_columns(profile, file_hash)
    columns, schema_log = enrich_schema(columns, profile)
    summary = {"kind": "reference", "label": REFERENCE_LABEL, "callable": True}
    hypotheses, logs = plan_hypotheses(columns, summary)
    columns = apply_target(columns, meta["positive_column"])
    config = {
        "columns": columns,
        "target": meta["positive_column"],
        "positive": meta["positive_value"],
        "binarise": None,
        "model": {"kind": "reference", "chosen": "gradient_boosting"},
        "threshold": None,
        "threshold_rule": None,
        "hypotheses": hypotheses,
        "n_boot": n_boot,
        "sampling": None,
        "agent_log": [_stable(schema_log), *[_stable(item) for item in logs]],
    }
    return run_battery(frame, config, seed=seed, input_hash=file_hash)


def _stable(entry: dict) -> dict:
    return {
        "agent": entry.get("agent"),
        "model": entry.get("model"),
        "prompt_hash": entry.get("prompt_hash"),
        "input_tokens": entry.get("input_tokens", 0),
        "output_tokens": entry.get("output_tokens", 0),
        "latency_ms": 0 if entry.get("model") == "heuristic" else entry.get("latency_ms", 0),
    }
