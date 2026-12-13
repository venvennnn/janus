"""Heuristic column roles. Documentation hints apply only to the matching sample file."""

from __future__ import annotations

import json
import re
from pathlib import Path

from janus.lab.canon import sha256_bytes
from janus.lab.constants import ROLES

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_CSV = ROOT / "samples" / "german_credit" / "german_credit.csv"
HINTS_PATH = ROOT / "samples" / "german_credit" / "schema_hints.json"

_PROTECTED = {
    "sex",
    "gender",
    "age",
    "race",
    "ethnic",
    "ethnicity",
    "religion",
    "marital",
    "nationality",
    "disability",
    "foreign",
    "citizen",
}
_PROXY = {"postcode", "zipcode", "zip", "postal", "language", "surname", "lastname", "firstname", "geo"}
_TARGET = {"class", "target", "label", "default", "approved", "outcome", "y"}
_SCORE = {"score", "proba", "probability", "prediction"}
_DECISION = {"decision", "approved_flag"}
_ACTIONABLE = {
    "savings",
    "checking",
    "income",
    "employment",
    "duration",
    "amount",
    "balance",
    "housing",
    "purpose",
    "phone",
    "telephone",
    "job",
    "property",
}
_IMMUTABLE = {"history", "residence", "dependents", "guarantor", "parties"}


def sample_file_hash() -> str | None:
    if not SAMPLE_CSV.is_file():
        return None
    return sha256_bytes(SAMPLE_CSV.read_bytes())


def draft_columns(profile: dict, file_hash: str) -> tuple[list[dict], dict]:
    hints = _hints_for(file_hash)
    columns = []
    for record in profile["columns"]:
        columns.append(_one(record, hints))
    meta = {
        "source": "dataset documentation" if hints else "heuristic",
        "positive_column": (hints or {}).get("positive_column"),
        "positive_value": (hints or {}).get("positive_value"),
        "positive_label": (hints or {}).get("positive_label"),
        "file_hash": file_hash,
    }
    return columns, meta


def _hints_for(file_hash: str) -> dict | None:
    expected = sample_file_hash()
    if not expected or file_hash != expected or not HINTS_PATH.is_file():
        return None
    return json.loads(HINTS_PATH.read_text(encoding="utf-8"))


def _one(record: dict, hints: dict | None) -> dict:
    name = record["name"]
    hinted = ((hints or {}).get("columns") or {}).get(name) or {}
    role = hinted.get("role") or _role(record)
    if role not in ROLES:
        role = "immutable"
    if record.get("pii"):
        role = "drop"
    if record.get("constant"):
        role = "drop"
    if record.get("id_like") and role not in {"target", "model_score", "model_decision"}:
        role = "id"
    direction = hinted.get("direction") or ("either" if role == "actionable" else "none")
    cost = hinted.get("cost") or ("medium" if role == "actionable" else "none")
    low, high = _range(record, role, name)
    documented = bool(hinted) and not record.get("pii")
    decoded = {str(k): str(v) for k, v in (hinted.get("decoded") or {}).items()}
    if documented:
        note = "from the dataset documentation, please confirm"
        confidence = 0.92
        source = "documentation"
        guess = False
    else:
        note = "guess, please confirm" if role != "drop" else ""
        confidence = 0.8 if _tokens(name) & _PROTECTED else 0.45
        source = "heuristic"
        guess = True
    description = hinted.get("description") or _describe(record, role)
    return {
        "name": name,
        "type": record["type"],
        "description": description,
        "decoded": decoded,
        "decoded_note": note if decoded or guess else "",
        "role": role,
        "direction": direction if role == "actionable" else "none",
        "range_low": low if role == "actionable" and record["type"] == "numeric" else None,
        "range_high": high if role == "actionable" and record["type"] == "numeric" else None,
        "cost": cost if role == "actionable" else "none",
        "confidence": confidence,
        "guess": guess,
        "source": source,
        "warning": _warning(name, role),
    }


def _role(record: dict) -> str:
    name = record["name"]
    tokens = _tokens(name)
    if tokens & _TARGET or name.lower() in _TARGET:
        return "target"
    if tokens & _DECISION:
        return "model_decision"
    if tokens & _SCORE:
        return "model_score"
    if record.get("pii") or record.get("constant"):
        return "drop"
    if record.get("id_like"):
        return "id"
    if tokens & _PROTECTED:
        return "protected"
    if tokens & _PROXY:
        return "possible_proxy"
    if tokens & _ACTIONABLE:
        return "actionable"
    if tokens & _IMMUTABLE:
        return "immutable"
    if record["type"] == "numeric":
        return "actionable"
    return "immutable"


def _range(record: dict, role: str, name: str) -> tuple[float | None, float | None]:
    if role != "actionable" or record["type"] != "numeric":
        return None, None
    stats = record.get("stats") or {}
    low = stats.get("p01")
    high = stats.get("p99")
    if low is None or high is None:
        return None, None
    if any(token in _tokens(name) for token in ("savings", "income", "amount", "balance")) and low < 0:
        low = 0.0
    return low, high


def _describe(record: dict, role: str) -> str:
    kind = record["type"].replace("_", " ")
    if record.get("pii"):
        return "Likely personal data. Dropped unless you change the role."
    if record.get("constant"):
        return "Constant column. Dropped because it cannot change a decision."
    if role == "target":
        return f"Suggested target. {kind} column."
    if role == "protected":
        return f"Suggested protected attribute. {kind} column."
    if role == "possible_proxy":
        return f"Suggested proxy for a protected attribute. {kind} column."
    if role == "actionable":
        return f"Suggested actionable field a person might change. {kind} column."
    if role == "id":
        return "Suggested identifier. Not used as a feature."
    return f"{kind} column."


def _warning(name: str, role: str) -> str | None:
    if _tokens(name) & _PROTECTED and role not in {"protected", "drop", "target"}:
        return "This name looks like a protected attribute."
    return None


def _tokens(name: str) -> set[str]:
    return {part for part in re.split(r"[^a-z0-9]+", name.lower()) if part}


def public_schema(columns: list[dict]) -> list[dict]:
    """Fields the engine and the agents are allowed to keep."""
    cleaned = []
    for column in columns:
        role = column.get("role")
        if role not in ROLES:
            raise ValueError(f"Unknown role for {column.get('name')}.")
        cleaned.append(
            {
                "name": str(column["name"]),
                "type": str(column.get("type") or "categorical"),
                "description": str(column.get("description") or ""),
                "decoded": {str(k): str(v) for k, v in (column.get("decoded") or {}).items()},
                "decoded_note": str(column.get("decoded_note") or ""),
                "role": role,
                "direction": column.get("direction") if column.get("direction") in {"up", "down", "either"} else "none",
                "range_low": _num(column.get("range_low")),
                "range_high": _num(column.get("range_high")),
                "cost": column.get("cost") if column.get("cost") in {"low", "medium", "high"} else "none",
                "confidence": _num(column.get("confidence")) or 0.0,
                "guess": bool(column.get("guess", True)),
                "source": str(column.get("source") or "user"),
            }
        )
    return cleaned


def apply_target(columns: list[dict], target: str) -> list[dict]:
    found = False
    out = []
    for column in columns:
        row = dict(column)
        if row["name"] == target:
            row["role"] = "target"
            found = True
        elif row["role"] == "target":
            row["role"] = "immutable"
        out.append(row)
    if not found:
        from janus.lab.errors import LabError

        raise LabError(f"Target column {target} is not in the confirmed schema.")
    return out


def _num(value):
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number
