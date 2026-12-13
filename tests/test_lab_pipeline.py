"""Determinism and the score-column path on the real German Credit file."""

import csv
from pathlib import Path

import numpy as np
import pandas as pd

from janus.lab.battery import run_battery
from janus.lab.canon import dumps
from janus.lab.constants import CALLABLE_REASON, DEFAULT_SEED
from janus.lab.models import fit_reference, make_target, reference_model
from janus.lab.parse import parse_csv_bytes
from janus.lab.pipeline import run_default
from janus.lab.profile import profile_frame
from janus.lab.schema import apply_target, draft_columns

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "samples" / "german_credit" / "german_credit.csv"
RAW = ROOT / "samples" / "german_credit" / "german.data"


def test_sample_header_does_not_change_values():
    original = RAW.read_text(encoding="ascii").splitlines()[0].split()
    with CSV.open(encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    assert len(rows) == 1001
    assert len(rows[0]) == 21
    assert rows[0][8] == "personal_status_sex"
    assert rows[0][12] == "age"
    assert rows[0][19] == "foreign_worker"
    assert rows[1] == original


def test_parse_error_includes_the_line_number():
    parsed = parse_csv_bytes(b"a,b\n1,2\n3\n4,5\n", "tiny.csv")
    assert parsed.errors[0]["line"] == 3
    assert len(parsed.frame) == 2


def test_two_default_runs_are_byte_identical():
    raw = CSV.read_bytes()
    parsed = parse_csv_bytes(raw, "german_credit.csv", seed=DEFAULT_SEED)
    first = run_default(parsed.frame, parsed.sha256, DEFAULT_SEED)
    second = run_default(parsed.frame, parsed.sha256, DEFAULT_SEED)
    assert dumps(first) == dumps(second)
    assert first["n_rows"] == 1000
    assert first["n_columns"] == 21
    assert first["input_hash"] == parsed.sha256
    assert first["seed"] == DEFAULT_SEED


def test_option_a_skips_tests_that_need_a_callable_model():
    raw = CSV.read_bytes()
    parsed = parse_csv_bytes(raw, "german_credit.csv", seed=DEFAULT_SEED)
    profile = profile_frame(parsed.frame)
    columns, meta = draft_columns(profile, parsed.sha256)
    columns = apply_target(columns, meta["positive_column"])
    y = make_target(parsed.frame[meta["positive_column"]], meta["positive_value"], None)
    bundle = fit_reference(parsed.frame, y, columns, DEFAULT_SEED)
    model = reference_model(bundle, "gradient_boosting")
    scores = model.predict_proba(parsed.frame)
    framed = parsed.frame.copy()
    framed["reference_score"] = np.round(scores, 6)
    profile = profile_frame(framed)
    columns, _meta = draft_columns(profile, "not-the-sample")
    columns = apply_target(columns, "class")
    for column in columns:
        if column["name"] == "reference_score":
            column["role"] = "model_score"
    config = {
        "columns": columns,
        "target": "class",
        "positive": "1",
        "binarise": None,
        "model": {"kind": "column", "column": "reference_score", "value_kind": "score"},
        "threshold": float(np.quantile(scores, 0.3)),
        "hypotheses": [],
        "n_boot": 40,
        "agent_log": [],
    }
    result = run_battery(framed, config, seed=DEFAULT_SEED, input_hash="scores-csv")
    assert CALLABLE_REASON in result["families"]["gameability"]["reason"]
    assert CALLABLE_REASON in result["families"]["invariance"]["reason"]
    assert result["families"]["group_fairness"]["status"] == "ok"
    assert result["families"]["proxy"]["status"] == "ok"
    assert result["families"]["data_checks"]["status"] == "ok"
    assert result["families"]["calibration"]["status"] == "ok"
    assert isinstance(framed, pd.DataFrame)
