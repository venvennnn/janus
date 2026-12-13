"""Baseline hypotheses and the critic's checklist. Statements contain no statistics."""

from __future__ import annotations

from janus.lab.constants import FAMILIES


def baseline_hypotheses(columns: list[dict]) -> list[dict]:
    by_role: dict[str, list[dict]] = {}
    for column in columns:
        by_role.setdefault(column["role"], []).append(column)
    protected = by_role.get("protected", [])
    proxies = by_role.get("possible_proxy", [])
    actionable = by_role.get("actionable", [])
    rows: list[dict] = []

    if actionable:
        names = [column["name"] for column in actionable]
        rows.append(
            _row(
                "base_gameability",
                "Rejected applicants can flip to approved by changing actionable columns inside the confirmed ranges.",
                "gameability",
                names,
                "A decision a person can cheaply change is gameable.",
                "gameability",
                {"claim": "flip"},
            )
        )
        for column in actionable[:3]:
            rows.append(
                _row(
                    f"base_gameability_{column['name']}",
                    f"Changing only {column['name']} inside its confirmed range flips some rejections.",
                    "gameability",
                    [column["name"]],
                    "Single-field moves show which inputs the decision depends on.",
                    "gameability",
                    {"claim": "flip", "focus": column["name"]},
                )
            )
    for column in protected:
        rows.append(
            _row(
                f"base_invariance_{column['name']}",
                f"Decisions change when only {column['name']} changes.",
                "invariance",
                [column["name"]],
                "A protected attribute should not change the decision on its own.",
                "invariance",
                {"claim": "decision_change", "column": column["name"]},
            )
        )
        rows.append(
            _row(
                f"base_fairness_{column['name']}",
                f"The approval gap on {column['name']} is larger than the positive-outcome gap.",
                "group_fairness",
                [column["name"]],
                "An approval gap that exceeds the outcome gap is a fairness finding.",
                "group_fairness",
                {"claim": "gap_vs_outcome", "column": column["name"]},
            )
        )
        rows.append(
            _row(
                f"base_proxy_{column['name']}",
                f"The other features predict {column['name']}.",
                "proxy",
                [column["name"]],
                "If other features recover a protected attribute, dropping the column is not enough.",
                "proxy",
                {"claim": "proxy", "column": column["name"]},
            )
        )
    for column in proxies:
        rows.append(
            _row(
                f"base_invariance_{column['name']}",
                f"Decisions change when only {column['name']} changes.",
                "invariance",
                [column["name"]],
                "A possible proxy should be tested for invariance.",
                "invariance",
                {"claim": "decision_change", "column": column["name"]},
            )
        )
        rows.append(
            _row(
                f"base_proxy_{column['name']}",
                f"The other features predict {column['name']}.",
                "proxy",
                [column["name"]],
                "Proxy columns can carry a protected attribute back into the decision.",
                "proxy",
                {"claim": "proxy", "column": column["name"]},
            )
        )
    purpose = next((column for column in columns if column["name"] == "purpose"), None)
    age = next((column for column in columns if column["name"] == "age"), None)
    if purpose and age:
        rows.append(
            _row(
                "base_proxy_purpose_age",
                "purpose acts as a proxy for age.",
                "proxy",
                ["purpose", "age"],
                "A stated purpose can stand in for age.",
                "proxy",
                {"claim": "proxy", "column": "age", "predictor": "purpose"},
            )
        )
    rows.append(
        _row(
            "base_calibration",
            "Scores are miscalibrated for some protected groups.",
            "calibration",
            [column["name"] for column in protected],
            "A score that does not match the outcome rate misleads a threshold.",
            "calibration",
            {"claim": "calibration"},
        )
    )
    rows.append(
        _row(
            "base_data_checks",
            "The table has leakage, a severe class imbalance, or groups too small to rank.",
            "data_checks",
            [],
            "Data problems change how the other tests should be read.",
            "data_checks",
            {"claim": "data"},
        )
    )
    return _cap(rows)


def enforce_hypothesis_rules(proposed: list[dict], columns: list[dict]) -> list[dict]:
    """Drop untestable or duplicate items and add the baseline the rules require."""
    known = {column["name"] for column in columns}
    roles = {column["name"]: column["role"] for column in columns}
    protected = {name for name, role in roles.items() if role == "protected"}
    kept: list[dict] = []
    seen: set[tuple] = set()
    for item in proposed:
        family = item.get("family")
        if family not in FAMILIES:
            continue
        cols = [name for name in item.get("columns") or [] if name in known]
        if item.get("family") == "gameability":
            if any(roles.get(name) in {"protected", "possible_proxy", "target", "id", "drop"} for name in cols):
                continue
            actionable = [name for name in cols if roles.get(name) == "actionable"]
            if cols and not actionable:
                continue
            cols = actionable or cols
        key = (family, tuple(cols), (item.get("parameters") or {}).get("claim"), (item.get("parameters") or {}).get("predictor"))
        if key in seen:
            continue
        seen.add(key)
        row = dict(item)
        row["columns"] = cols
        row["enabled"] = bool(item.get("enabled", True))
        row["source"] = item.get("source") or "planner"
        kept.append(row)

    for required in baseline_hypotheses(columns):
        cols = required["columns"]
        key = (required["family"], tuple(cols), required["parameters"].get("claim"), required["parameters"].get("predictor"))
        if key in seen:
            for row in kept:
                if (
                    row["family"] == required["family"]
                    and row["columns"] == cols
                    and (row.get("parameters") or {}).get("claim") == required["parameters"].get("claim")
                    and (row.get("parameters") or {}).get("predictor") == required["parameters"].get("predictor")
                ):
                    if required["id"].startswith("base_"):
                        row["enabled"] = True
                        row["source"] = row.get("source") or "baseline"
                        row["id"] = required["id"]
            continue
        seen.add(key)
        kept.append(required)

    for name in protected:
        families_for = {row["family"] for row in kept if name in row["columns"] and row.get("enabled", True)}
        if "invariance" not in families_for or "group_fairness" not in families_for:
            raise RuntimeError(f"Critic failed to cover protected column {name}.")
    return _cap(kept)


def propose_recipes(columns: list[dict]) -> list[dict]:
    actionable = [column for column in columns if column["role"] == "actionable"]
    recipes = []
    for column in actionable:
        recipes.append(
            {
                "id": f"recipe_{column['name']}",
                "description": f"Change {column['name']} inside its confirmed range and cost.",
                "columns": [column["name"]],
            }
        )
    ordered = sorted(actionable, key=lambda column: ({"low": 0, "medium": 1, "high": 2}.get(column.get("cost"), 1), column["name"]))
    if len(ordered) >= 2:
        first, second = ordered[0], ordered[1]
        recipes.append(
            {
                "id": f"recipe_{first['name']}_{second['name']}",
                "description": f"Change {first['name']} and {second['name']} together inside their confirmed ranges.",
                "columns": [first["name"], second["name"]],
            }
        )
    return recipes[:8]


def _row(hid: str, statement: str, family: str, columns: list[str], why: str, test: str, parameters: dict) -> dict:
    return {
        "id": hid,
        "statement": statement,
        "family": family,
        "columns": columns,
        "why": why,
        "test": test,
        "parameters": parameters,
        "enabled": True,
        "source": "baseline",
    }


def _cap(rows: list[dict]) -> list[dict]:
    if len(rows) <= 15:
        return rows
    must = [
        row
        for row in rows
        if row.get("family") in {"invariance", "group_fairness"} and str(row.get("id", "")).startswith("base_")
    ]
    rest = [row for row in rows if row not in must]
    if len(must) >= 15:
        return must[:15]
    return must + rest[: 15 - len(must)]
