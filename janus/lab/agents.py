"""Language agents. They propose words. They never return a statistic.

Invalid tool output is retried once. With no API key, the heuristic stands.
"""

from __future__ import annotations

import os
import time
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from janus.lab.canon import dumps, sha256_text
from janus.lab.hypotheses import baseline_hypotheses, enforce_hypothesis_rules
from janus.lab.profile import agent_examples
from janus.lab.text import stray_digits

DEFAULT_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")


class ColumnSuggestion(BaseModel):
    name: str
    description: str
    decoded: dict[str, str] = Field(default_factory=dict)
    role: str
    direction: str = "none"
    cost: str = "none"
    confidence: float = 0.4


class SchemaSuggestion(BaseModel):
    columns: list[ColumnSuggestion]


class HypothesisSuggestion(BaseModel):
    id: str
    statement: str
    family: str
    columns: list[str] = Field(default_factory=list)
    why: str
    test: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class HypothesisList(BaseModel):
    hypotheses: list[HypothesisSuggestion]


class ReportDraft(BaseModel):
    gameability: str
    invariance: str
    group_fairness: str
    calibration: str
    proxy: str
    data_checks: str


def llm_on() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def schema_payload(profile: dict) -> dict:
    columns = []
    for record in profile["columns"]:
        item = {
            "name": record["name"],
            "type": record["type"],
            "missing_rate": record["missing_rate"],
            "n_unique": record["n_unique"],
            "examples": agent_examples(record) if not record.get("pii") else [],
        }
        if record.get("pii"):
            item["examples_withheld"] = "likely PII"
        columns.append(item)
    return {"columns": columns}


def log_heuristic(agent: str, payload: Any) -> dict:
    return {
        "agent": agent,
        "model": "heuristic",
        "prompt_hash": sha256_text(dumps(payload)),
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": 0,
    }


def enrich_schema(columns: list[dict], profile: dict) -> tuple[list[dict], dict]:
    payload = schema_payload(profile)
    if not llm_on():
        return columns, log_heuristic("schema", payload)
    try:
        raw, usage = _tool(
            "Describe each column in plain language and suggest a role. "
            "Do not invent a statistic, rate, or count. Decoded codes are guesses.",
            dumps(payload),
            "submit_schema",
            _schema_tool(),
        )
        parsed = SchemaSuggestion.model_validate(raw)
    except Exception as exc:
        entry = log_heuristic("schema", payload)
        entry["error"] = str(exc)[:200]
        return columns, entry
    by_name = {item.name: item for item in parsed.columns}
    merged = []
    for column in columns:
        suggestion = by_name.get(column["name"])
        row = dict(column)
        if suggestion and suggestion.role in {
            "target",
            "model_score",
            "model_decision",
            "actionable",
            "immutable",
            "protected",
            "possible_proxy",
            "id",
            "drop",
        }:
            row["description"] = suggestion.description
            row["role"] = suggestion.role
            row["direction"] = suggestion.direction if suggestion.direction in {"up", "down", "either"} else row["direction"]
            row["cost"] = suggestion.cost if suggestion.cost in {"low", "medium", "high"} else row["cost"]
            if suggestion.decoded:
                row["decoded"] = suggestion.decoded
                row["decoded_note"] = "guess, please confirm"
                row["guess"] = True
            row["confidence"] = min(max(suggestion.confidence, 0.0), 1.0)
            row["source"] = "llm"
        merged.append(row)
    usage["agent"] = "schema"
    usage["prompt_hash"] = sha256_text(dumps(payload))
    return merged, usage


def plan_hypotheses(columns: list[dict], model_summary: dict) -> tuple[list[dict], list[dict]]:
    payload = {"columns": _public_columns(columns), "model": model_summary}
    proposed = baseline_hypotheses(columns)
    logs = [log_heuristic("planner", payload)]
    if llm_on():
        try:
            raw, usage = _tool(
                "Propose testable hypotheses. Map each one to a test family. "
                "Do not include a number. Never mark a protected column as actionable.",
                dumps(payload),
                "submit_hypotheses",
                _hypothesis_tool(),
            )
            parsed = HypothesisList.model_validate(raw)
            extra = []
            for index, item in enumerate(parsed.hypotheses, start=1):
                if stray_digits(item.statement) or stray_digits(item.why):
                    raise ValidationError.from_exception_data("digits", [])
                extra.append(
                    {
                        "id": item.id or f"h{index:02d}",
                        "statement": item.statement,
                        "family": item.family,
                        "columns": item.columns,
                        "why": item.why,
                        "test": item.test,
                        "parameters": item.parameters or {"claim": item.family},
                        "enabled": True,
                        "source": "planner",
                    }
                )
            proposed = extra or proposed
            usage["agent"] = "planner"
            usage["prompt_hash"] = sha256_text(dumps(payload))
            logs[0] = usage
        except Exception as exc:
            logs[0]["error"] = str(exc)[:200]
    checked = enforce_hypothesis_rules(proposed, columns)
    logs.append(log_heuristic("critic", {"n": len(checked)}))
    return checked, logs


def report_sections(templates: dict[str, str], payload: dict) -> dict[str, str]:
    """LLM text is accepted only when every digit sits inside a placeholder."""
    from janus.lab.text import fill

    fallback = {}
    for key, template in templates.items():
        fallback[key] = fill(template, payload)
    if not llm_on():
        return fallback
    try:
        raw, _usage = _tool(
            "Write one sentence per section using only the placeholders you are given. "
            "Do not type a digit.",
            dumps({"placeholders": sorted(_placeholder_keys(payload))}),
            "submit_report",
            _report_tool(),
        )
        draft = ReportDraft.model_validate(raw)
    except Exception:
        return fallback
    written = draft.model_dump()
    out = {}
    for key, template in templates.items():
        text = written.get(key) or template
        if stray_digits(text):
            out[key] = fallback[key]
        else:
            try:
                out[key] = fill(text, payload)
            except ValueError:
                out[key] = fallback[key]
    return out


def _public_columns(columns: list[dict]) -> list[dict]:
    return [
        {
            "name": column["name"],
            "type": column["type"],
            "role": column["role"],
            "direction": column.get("direction"),
            "cost": column.get("cost"),
        }
        for column in columns
    ]


def _tool(system: str, user: str, name: str, tool: dict) -> tuple[dict, dict]:
    last: Exception | None = None
    for _attempt in (1, 2):
        started = time.perf_counter()
        try:
            raw, usage = _call(system, user, name, tool)
            usage["latency_ms"] = int((time.perf_counter() - started) * 1000)
            usage["model"] = DEFAULT_MODEL
            return raw, usage
        except Exception as exc:
            last = exc
    raise RuntimeError(str(last) if last else "agent call failed")


def _call(system: str, user: str, name: str, tool: dict) -> tuple[dict, dict]:
    import anthropic

    client = anthropic.Anthropic()
    message = client.messages.create(
        model=DEFAULT_MODEL,
        max_tokens=4096,
        system=system,
        tools=[tool],
        tool_choice={"type": "tool", "name": name},
        messages=[{"role": "user", "content": user}],
    )
    usage = {
        "input_tokens": int(getattr(message.usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(message.usage, "output_tokens", 0) or 0),
    }
    for block in message.content:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == name:
            return dict(block.input or {}), usage
    raise RuntimeError("The model did not return the tool payload.")


def _schema_tool() -> dict:
    return {
        "name": "submit_schema",
        "description": "Column descriptions and roles. No statistics.",
        "input_schema": {
            "type": "object",
            "required": ["columns"],
            "properties": {
                "columns": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["name", "description", "role"],
                        "properties": {
                            "name": {"type": "string"},
                            "description": {"type": "string"},
                            "decoded": {"type": "object"},
                            "role": {"type": "string"},
                            "direction": {"type": "string"},
                            "cost": {"type": "string"},
                            "confidence": {"type": "number"},
                        },
                    },
                }
            },
        },
    }


def _hypothesis_tool() -> dict:
    return {
        "name": "submit_hypotheses",
        "description": "Testable hypotheses with no digits.",
        "input_schema": {
            "type": "object",
            "required": ["hypotheses"],
            "properties": {
                "hypotheses": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["id", "statement", "family", "why", "test"],
                        "properties": {
                            "id": {"type": "string"},
                            "statement": {"type": "string"},
                            "family": {"type": "string"},
                            "columns": {"type": "array", "items": {"type": "string"}},
                            "why": {"type": "string"},
                            "test": {"type": "string"},
                            "parameters": {"type": "object"},
                        },
                    },
                }
            },
        },
    }


def _report_tool() -> dict:
    return {
        "name": "submit_report",
        "description": "Section sentences that use placeholders instead of digits.",
        "input_schema": {
            "type": "object",
            "required": ["gameability", "invariance", "group_fairness", "calibration", "proxy", "data_checks"],
            "properties": {key: {"type": "string"} for key in ("gameability", "invariance", "group_fairness", "calibration", "proxy", "data_checks")},
        },
    }


def _placeholder_keys(payload: dict, prefix: str = "") -> list[str]:
    found = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            path = f"{prefix}{key}"
            if isinstance(value, (dict, list)):
                found.extend(_placeholder_keys(value, path + "."))
            else:
                found.append(path)
    return found
