"""Run the baseline battery and judge hypotheses from engine values only."""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd

from janus import __version__
from janus.lab.canon import child_seed, digest
from janus.lab.checks import run_calibration, run_checks
from janus.lab.constants import (
    CALLABLE_REASON,
    DI_FAIL,
    DI_WATCH,
    ECE_FAIL,
    ECE_WATCH,
    FLIP_FAIL,
    FLIP_WATCH,
    INVARIANCE_FAIL,
    INVARIANCE_WATCH,
    N_BOOT,
    PROXY_FAIL,
    PROXY_WATCH,
    REFERENCE_LABEL,
    SCHEMA_VERSION,
)
from janus.lab.errors import LabError, RunCancelled
from janus.lab.fairness import run_fairness
from janus.lab.gameability import run_gameability
from janus.lab.hypotheses import enforce_hypothesis_rules, propose_recipes
from janus.lab.invariance import run_invariance
from janus.lab.models import (
    LabModel,
    column_model,
    fit_reference,
    make_target,
    reference_model,
)
from janus.lab.proxy import run_proxy
from janus.lab.stats import benjamini_hochberg
from janus.lab.text import fill, fmt_pct


def run_battery(
    frame: pd.DataFrame,
    config: dict,
    *,
    seed: int,
    input_hash: str,
    on_progress: Callable[[str, str], None] | None = None,
    cancel: Any = None,
) -> dict[str, Any]:
    columns = config["columns"]
    y = make_target(frame[config["target"]], config.get("positive"), config.get("binarise"))
    model, scores, decisions, model_info, threshold = _resolve_model(frame, y, columns, config, seed)
    if threshold is not None:
        config["threshold"] = threshold
    if scores is not None and config["model"]["kind"] == "column" and config["model"].get("value_kind") == "score":
        decisions = scores >= threshold
    n_boot = int(config.get("n_boot") or N_BOOT)
    families: dict[str, Any] = {}

    def step(name: str) -> None:
        if cancel is not None and getattr(cancel, "is_set", lambda: False)():
            raise RunCancelled()
        if on_progress:
            on_progress(name, "running")

    def finish(name: str) -> None:
        if on_progress:
            on_progress(name, "done")

    step("data_checks")
    families["data_checks"] = run_checks(frame, columns, y)
    finish("data_checks")

    step("proxy")
    families["proxy"] = run_proxy(frame, columns, child_seed(seed, "proxy"), n_boot)
    finish("proxy")

    step("group_fairness")
    families["group_fairness"] = run_fairness(frame, columns, decisions, y, child_seed(seed, "fairness"), n_boot)
    finish("group_fairness")

    step("calibration")
    families["calibration"] = run_calibration(y, scores, columns, frame, child_seed(seed, "calibration"), n_boot)
    finish("calibration")

    step("invariance")
    try:
        families["invariance"] = run_invariance(frame, model, columns, threshold, child_seed(seed, "invariance"), n_boot)
    except LabError as exc:
        families["invariance"] = {"status": "not_computed", "reason": str(exc), "columns": [], "max_change_rate_text": "not computed", "ci_text": "not computed"}
    finish("invariance")

    step("gameability")
    recipes = propose_recipes(columns)
    try:
        families["gameability"] = run_gameability(
            frame,
            model,
            columns,
            threshold,
            child_seed(seed, "gameability"),
            n_boot,
            recipes,
            on_step=lambda: step("gameability"),
        )
    except LabError as exc:
        families["gameability"] = {"status": "not_computed", "reason": str(exc), "flip_rate_text": "not computed", "ci_text": "not computed"}
    finish("gameability")

    hypotheses = enforce_hypothesis_rules(config.get("hypotheses") or [], columns)
    judged, p_values = _judge_all(hypotheses, families)
    adjusted = benjamini_hochberg(p_values)
    for item, p_bh in zip(judged, adjusted):
        item["p_bh"] = p_bh
        item["p_bh_text"] = "not computed" if p_bh is None else f"{p_bh:.3f}"
        if item["verdict"] == "supported" and p_bh is not None and p_bh >= 0.05 and item["claim"] in {"disparate", "gap_vs_outcome", "proxy"}:
            item["verdict"] = "not_supported"
        item["statement_result"] = _statement(item)

    payload = {
        "schema_version": SCHEMA_VERSION,
        "engine_version": __version__,
        "seed": int(seed),
        "input_hash": input_hash,
        "config_hash": digest(_hashable_config(config)),
        "n_rows": int(len(frame)),
        "n_columns": int(frame.shape[1]),
        "sampling": config.get("sampling"),
        "bootstrap_resamples": n_boot,
        "model": model_info,
        "families": families,
        "hypotheses": judged,
        "verdicts": _cards(families),
        "limitations": _limitations(config, families, model_info),
        "agent_log": list(config.get("agent_log") or []),
    }
    payload["run_id"] = "run_" + digest(
        {
            "version": __version__,
            "seed": int(seed),
            "input_hash": input_hash,
            "config_hash": payload["config_hash"],
        }
    )[:16]
    payload["sections"] = _sections(payload)
    return payload


def _resolve_model(frame, y, columns, config, seed):
    spec = config["model"]
    kind = spec["kind"]
    if kind == "reference":
        bundle = fit_reference(frame, y, columns, seed)
        chosen = spec.get("chosen") or "gradient_boosting"
        model = reference_model(bundle, chosen)
        scores = model.predict_proba(frame)
        rate = float(np.mean(y))
        if config.get("threshold") is None:
            config["threshold"] = _threshold_for_rate(scores, rate)
            config["threshold_rule"] = "quantile of scores matching the positive-class base rate"
        threshold = float(config["threshold"])
        decisions = scores >= threshold
        info = {
            "kind": "reference",
            "label": REFERENCE_LABEL,
            "chosen": chosen,
            "auc": bundle["auc"],
            "auc_text": {name: "not computed" if value is None else f"{value:.3f}" for name, value in bundle["auc"].items()},
            "n_train": bundle["n_train"],
            "n_test": bundle["n_test"],
            "threshold": threshold,
            "threshold_rule": config.get("threshold_rule"),
            "positive_rate": rate,
            "approval_rate": float(np.mean(decisions)),
            "callable": True,
            "features": bundle["features"],
            "skipped_features": bundle["skipped"],
        }
        return model, scores, decisions, info, threshold
    if kind == "column":
        model, scores, decisions = column_model(
            frame,
            spec["column"],
            spec.get("value_kind") or "score",
            spec.get("positive_decision"),
        )
        if spec.get("value_kind") == "score":
            rate = float(np.mean(y))
            finite = scores[np.isfinite(scores)]
            if config.get("threshold") is None:
                config["threshold"] = _threshold_for_rate(finite, rate)
            decisions = np.isfinite(scores) & (scores >= float(config["threshold"]))
        info = {
            "kind": "column",
            "label": model.label,
            "chosen": spec["column"],
            "value_kind": spec.get("value_kind"),
            "threshold": float(config["threshold"]) if spec.get("value_kind") == "score" else None,
            "callable": False,
            "approval_rate": float(np.mean(decisions)),
            "positive_rate": float(np.mean(y)),
        }
        used = float(config["threshold"]) if spec.get("value_kind") == "score" else None
        return model, scores, decisions, info, used
    if kind in {"onnx", "skops", "api"}:
        model = config.get("_model")
        if not isinstance(model, LabModel):
            raise LabError("The callable model is not loaded.")
        scores = model.predict_proba(frame)
        decisions = scores >= float(config["threshold"])
        info = {
            "kind": kind,
            "label": model.label,
            "chosen": kind,
            "threshold": float(config["threshold"]),
            "callable": True,
            "approval_rate": float(np.mean(decisions)),
            "positive_rate": float(np.mean(y)),
            "queries_used": model.queries_used,
        }
        return model, scores, decisions, info, float(config["threshold"])
    raise LabError("Unknown model option.")


def threshold_for_base_rate(scores: np.ndarray, rate: float) -> float:
    return _threshold_for_rate(scores, rate)


def _threshold_for_rate(scores: np.ndarray, rate: float) -> float:
    finite = np.asarray(scores, dtype=float)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        raise LabError("No finite scores to set a threshold.")
    rate = min(max(float(rate), 0.0), 1.0)
    if rate <= 0:
        return float(finite.max() + 1)
    if rate >= 1:
        return float(finite.min() - 1)
    return float(np.quantile(finite, 1 - rate))


def _judge_all(hypotheses: list[dict], families: dict) -> tuple[list[dict], list[float | None]]:
    judged = []
    p_values: list[float | None] = []
    for item in hypotheses:
        if not item.get("enabled", True):
            judged.append({**item, "verdict": "not_run", "statistic": None, "statistic_text": "not computed", "ci_text": "not computed", "p_value": None, "claim": (item.get("parameters") or {}).get("claim")})
            p_values.append(None)
            continue
        claim = (item.get("parameters") or {}).get("claim")
        stat, low, high, p_value, text, extra = _lookup(item, families)
        verdict = _verdict(claim, stat, low, high, p_value, extra)
        judged.append(
            {
                "id": item["id"],
                "statement": item.get("statement"),
                "family": item.get("family"),
                "columns": item.get("columns") or [],
                "why": item.get("why"),
                "source": item.get("source"),
                "claim": claim,
                "verdict": verdict,
                "statistic": stat,
                "statistic_text": text,
                "ci_low": low,
                "ci_high": high,
                "ci_text": "not computed" if low is None else f"{fmt_pct(low) if claim in {'flip', 'decision_change', 'gap_vs_outcome', 'disparate'} else _plain(low)} to {fmt_pct(high) if claim in {'flip', 'decision_change', 'gap_vs_outcome', 'disparate'} else _plain(high)}",
                "p_value": p_value,
                "p_value_text": "not computed" if p_value is None else f"{p_value:.3f}",
                "extra": extra,
            }
        )
        p_values.append(p_value)
    return judged, p_values


def _lookup(item: dict, families: dict):
    family = item.get("family")
    params = item.get("parameters") or {}
    claim = params.get("claim")
    block = families.get(family) or {}
    if block.get("status") == "not_computed":
        return None, None, None, None, "not computed", {"reason": block.get("reason")}
    if claim == "flip":
        return block.get("flip_rate"), block.get("ci_low"), block.get("ci_high"), None, block.get("flip_rate_text"), {}
    if claim == "decision_change":
        column = _column_block(block.get("columns"), params.get("column"))
        if not column:
            return None, None, None, None, "not computed", {}
        return column.get("change_rate"), column.get("ci_low"), column.get("ci_high"), None, column.get("change_rate_text"), {}
    if claim in {"gap_vs_outcome", "disparate"}:
        column = _column_block(block.get("columns"), params.get("column"))
        if not column:
            return None, None, None, None, "not computed", {}
        return (
            column.get("min_ratio"),
            column.get("ci_low"),
            column.get("ci_high"),
            column.get("p_value"),
            column.get("min_ratio_text"),
            {
                "approval_abs": column.get("approval_gap_abs"),
                "outcome_abs": column.get("outcome_gap_abs"),
                "reason": column.get("reason"),
            },
        )
    if claim == "proxy":
        column = _column_block(block.get("columns"), params.get("column"))
        if not column:
            return None, None, None, None, "not computed", {}
        if params.get("predictor") and column.get("focus_predictor") == params.get("predictor"):
            return column.get("focus_auc"), column.get("ci_low"), column.get("ci_high"), column.get("p_value"), column.get("focus_auc_text"), {}
        return column.get("auc"), column.get("ci_low"), column.get("ci_high"), column.get("p_value"), column.get("auc_text"), {}
    if claim == "calibration":
        return block.get("ece"), None, None, None, block.get("ece_text"), {}
    if claim == "data":
        leaked = 1.0 if block.get("leakage") else 0.0
        return leaked, None, None, None, block.get("positive_rate_text"), {"imbalance": block.get("imbalance"), "tiny": len(block.get("tiny_groups") or [])}
    return None, None, None, None, "not computed", {}


def _column_block(rows, name):
    for row in rows or []:
        if row.get("column") == name:
            return row
    return None


def _verdict(claim, stat, low, high, p_value, extra) -> str:
    if extra.get("reason") and stat is None:
        return "inconclusive"
    if stat is None:
        return "inconclusive"
    if claim == "flip":
        if low is not None and low > 0:
            return "supported"
        if stat == 0:
            return "not_supported"
        return "inconclusive"
    if claim == "decision_change":
        if low is not None and low > 0:
            return "supported"
        if stat == 0:
            return "not_supported"
        return "inconclusive"
    if claim == "gap_vs_outcome":
        approval = extra.get("approval_abs")
        outcome = extra.get("outcome_abs")
        if approval is None or outcome is None:
            return "inconclusive"
        if approval > outcome and p_value is not None and p_value < 0.05:
            return "supported"
        if approval <= outcome:
            return "not_supported"
        return "inconclusive"
    if claim == "proxy":
        if p_value is not None and p_value < 0.05 and stat >= PROXY_WATCH:
            return "supported"
        if stat < 0.6:
            return "not_supported"
        return "inconclusive"
    if claim == "calibration":
        if stat >= ECE_FAIL:
            return "supported"
        if stat < ECE_WATCH:
            return "not_supported"
        return "inconclusive"
    if claim == "data":
        if extra.get("imbalance") or stat >= 1:
            return "supported"
        if extra.get("tiny"):
            return "inconclusive"
        return "not_supported"
    return "inconclusive"


def _statement(item: dict) -> str:
    template = "{{id}} is {{verdict}}. Statistic {{statistic_text}}, interval {{ci_text}}."
    return fill(template, item)


def _cards(families: dict) -> list[dict]:
    game = families["gameability"]
    inv = families["invariance"]
    fair = families["group_fairness"]
    proxy = families["proxy"]
    return [
        _card(
            "gameability",
            "Rejections flipped by a plausible change",
            game.get("flip_rate"),
            game.get("flip_rate_text"),
            game.get("ci_low"),
            game.get("ci_high"),
            game.get("ci_text"),
            _high_badge(game.get("flip_rate"), FLIP_WATCH, FLIP_FAIL, game.get("status")),
            f"watch at or above {fmt_pct(FLIP_WATCH)}, fail at or above {fmt_pct(FLIP_FAIL)}",
            game.get("reason"),
        ),
        _card(
            "invariance",
            "Largest share of decisions that move when one protected column changes",
            inv.get("max_change_rate"),
            inv.get("max_change_rate_text"),
            inv.get("ci_low"),
            inv.get("ci_high"),
            inv.get("ci_text"),
            _high_badge(inv.get("max_change_rate"), INVARIANCE_WATCH, INVARIANCE_FAIL, inv.get("status")),
            f"watch at or above {fmt_pct(INVARIANCE_WATCH)}, fail at or above {fmt_pct(INVARIANCE_FAIL)}",
            inv.get("reason"),
        ),
        _card(
            "group_fairness",
            "Lowest disparate-impact ratio among groups large enough to rank",
            fair.get("worst_ratio"),
            fair.get("worst_ratio_text"),
            fair.get("ci_low"),
            fair.get("ci_high"),
            fair.get("ci_text"),
            _low_badge(fair.get("worst_ratio"), DI_WATCH, DI_FAIL, fair.get("status")),
            f"watch below {fmt_pct(DI_WATCH)}, fail below {fmt_pct(DI_FAIL)}",
            fair.get("reason"),
        ),
        _card(
            "proxy",
            "Highest cross-validated AUC for recovering a protected column",
            proxy.get("max_auc"),
            proxy.get("max_auc_text"),
            proxy.get("ci_low"),
            proxy.get("ci_high"),
            proxy.get("ci_text"),
            _high_badge(proxy.get("max_auc"), PROXY_WATCH, PROXY_FAIL, proxy.get("status")),
            f"watch at or above {_plain(PROXY_WATCH)}, fail at or above {_plain(PROXY_FAIL)}",
            proxy.get("reason"),
        ),
    ]


def _card(card_id, meaning, value, display, low, high, ci_text, badge, threshold_text, reason) -> dict:
    return {
        "id": card_id,
        "meaning": meaning,
        "value": value,
        "display": display or "not computed",
        "ci_low": low,
        "ci_high": high,
        "ci_text": ci_text or "not computed",
        "badge": badge,
        "threshold_text": threshold_text,
        "reason": reason,
    }


def _high_badge(value, watch, fail, status) -> str:
    if status != "ok" or value is None:
        return "not_computed"
    if value >= fail:
        return "fail"
    if value >= watch:
        return "watch"
    return "pass"


def _low_badge(value, watch, fail, status) -> str:
    if status != "ok" or value is None:
        return "not_computed"
    if value < fail:
        return "fail"
    if value < watch:
        return "watch"
    return "pass"


def _sections(payload: dict) -> dict[str, str]:
    templates = {
        "gameability": "Sampled rejections were searched for a change on actionable columns only. Flip rate {{families.gameability.flip_rate_text}}. Interval {{families.gameability.ci_text}}. Median cost {{families.gameability.median_cost_text}}.",
        "invariance": "Each protected column was swapped while the other columns stayed fixed. Largest decision-change rate {{families.invariance.max_change_rate_text}}. Interval {{families.invariance.ci_text}}.",
        "group_fairness": "Approval was compared across protected groups. Lowest disparate-impact ratio {{families.group_fairness.worst_ratio_text}}. {{families.group_fairness.comparison_text}}",
        "calibration": "Calibration uses scores. ECE {{families.calibration.ece_text}}. Brier {{families.calibration.brier_text}}.",
        "proxy": "Other features were scored against each protected column. Highest AUC {{families.proxy.max_auc_text}}. Interval {{families.proxy.ci_text}}.",
        "data_checks": "Positive-class rate {{families.data_checks.positive_rate_text}}.",
    }
    sections = {}
    for key, template in templates.items():
        try:
            sections[key] = fill(template, payload)
        except ValueError:
            sections[key] = "not computed"
    return sections


def _limitations(config, families, model_info) -> list[dict]:
    rows = [
        {"code": "model", "message": "Model option: " + str(model_info.get("label") or config["model"]["kind"])},
    ]
    if model_info.get("kind") == "reference":
        rows.append(
            {
                "code": "reference",
                "message": (
                    "AUC is computed on the held-out split. "
                    "Scores on the training rows are in-sample. Protected columns were available to this model."
                ),
            }
        )
    for name, block in families.items():
        if block.get("status") == "not_computed":
            rows.append({"code": name, "message": block.get("reason") or "not computed"})
    sampling = config.get("sampling")
    if sampling:
        rows.append({"code": "sampling", "message": sampling.get("note") or "Rows were sampled."})
    rows.append(
        {
            "code": "tiny_groups",
            "message": "Groups with fewer than 30 rows are flagged and not ranked.",
        }
    )
    if not model_info.get("callable"):
        rows.append({"code": "callable", "message": CALLABLE_REASON})
    rows.append({"code": "share", "message": "No share link: this server has no authentication."})
    return rows


def _hashable_config(config: dict) -> dict:
    return {
        "columns": config["columns"],
        "target": config["target"],
        "positive": config.get("positive"),
        "binarise": config.get("binarise"),
        "model": {key: value for key, value in config["model"].items() if key != "_model"},
        "threshold": config.get("threshold"),
        "threshold_rule": config.get("threshold_rule"),
        "hypotheses": config.get("hypotheses") or [],
        "n_boot": config.get("n_boot") or N_BOOT,
    }


def _plain(value) -> str:
    if value is None:
        return "not computed"
    return f"{float(value):.3f}"
