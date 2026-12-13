"""Method parameters for the lab. These are not run results."""

from __future__ import annotations

SCHEMA_VERSION = "janus.lab.results.v1"
DEFAULT_SEED = 20260811
MAX_BYTES = 50 * 1024 * 1024
MAX_ROWS = 500_000
SAMPLE_ABOVE = 200_000
PREVIEW_ROWS = 20
N_BOOT = 1000
GAMEABILITY_SAMPLE = 300
TINY_GROUP = 30
QUERY_BUDGET = 20_000
TTL_SECONDS = 24 * 60 * 60
REFERENCE_LABEL = "Janus reference model, not your production model"
CALLABLE_REASON = (
    "Needs a callable model: upload it, connect the API, or use a reference model."
)

# Verdict thresholds. Shown on the cards from the engine payload.
FLIP_FAIL = 0.20
FLIP_WATCH = 0.05
DI_FAIL = 0.80
DI_WATCH = 0.90
INVARIANCE_FAIL = 0.10
INVARIANCE_WATCH = 0.02
PROXY_FAIL = 0.80
PROXY_WATCH = 0.70
ECE_FAIL = 0.10
ECE_WATCH = 0.05

COST_UNITS = {"low": 1.0, "medium": 3.0, "high": 8.0, "none": 3.0}

ROLES = (
    "target",
    "model_score",
    "model_decision",
    "actionable",
    "immutable",
    "protected",
    "possible_proxy",
    "id",
    "drop",
)
FAMILIES = (
    "gameability",
    "invariance",
    "group_fairness",
    "calibration",
    "proxy",
    "data_checks",
)
