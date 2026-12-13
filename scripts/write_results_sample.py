"""Write RESULTS_SAMPLE.md from a real engine run. Do not hand-edit the figures."""

from __future__ import annotations

import json
from pathlib import Path

from janus.lab.canon import dumps
from janus.lab.constants import DEFAULT_SEED
from janus.lab.parse import parse_csv_bytes
from janus.lab.pipeline import run_default

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "samples" / "german_credit" / "german_credit.csv"
OUT_JSON = ROOT / "samples" / "german_credit" / "results.json"
OUT_MD = ROOT / "RESULTS_SAMPLE.md"


def main() -> None:
    raw = CSV.read_bytes()
    parsed = parse_csv_bytes(raw, CSV.name, seed=DEFAULT_SEED)
    result = run_default(parsed.frame, parsed.sha256, DEFAULT_SEED)
    OUT_JSON.write_text(dumps(result) + "\n", encoding="ascii")
    lines = [
        "# German Credit sample crash test",
        "",
        "These figures are copied from `samples/german_credit/results.json`.",
        "That file is the `results.json` emitted by `python scripts/write_results_sample.py`.",
        "Do not edit the numbers by hand.",
        "",
        "## Run",
        "",
        f"- run_id: `{result['run_id']}`",
        f"- engine_version: `{result['engine_version']}`",
        f"- seed: `{result['seed']}`",
        f"- input_hash: `{result['input_hash']}`",
        f"- config_hash: `{result['config_hash']}`",
        f"- rows: `{result['n_rows']}`",
        f"- columns: `{result['n_columns']}`",
        f"- model: `{result['model']['label']}`",
        f"- chosen: `{result['model']['chosen']}`",
        "",
        "## Verdicts",
        "",
    ]
    for card in result["verdicts"]:
        lines.append(
            f"- {card['id']}: {card['display']} ({card['badge']}). "
            f"Interval {card['ci_text']}. {card['threshold_text']}. {card['meaning']}"
        )
        if card.get("reason"):
            lines.append(f"  - reason: {card['reason']}")
    lines.extend(["", "## Model scores", ""])
    auc = result["model"].get("auc_text") or {}
    for name, value in auc.items():
        lines.append(f"- {name} AUC: {value}")
    lines.append(f"- threshold: {json.dumps(result['model'].get('threshold'))}")
    lines.append(f"- approval_rate: {json.dumps(result['model'].get('approval_rate'))}")
    lines.extend(["", "## Families", ""])
    for name, block in result["families"].items():
        lines.append(f"### {name}")
        lines.append("")
        lines.append(f"- status: {block.get('status')}")
        if block.get("reason"):
            lines.append(f"- reason: {block['reason']}")
        for key in (
            "flip_rate_text",
            "ci_text",
            "median_cost_text",
            "n_sampled",
            "n_flipped",
            "max_change_rate_text",
            "worst_ratio_text",
            "comparison_text",
            "max_auc_text",
            "ece_text",
            "brier_text",
            "positive_rate_text",
        ):
            if block.get(key) is not None:
                lines.append(f"- {key}: {block[key]}")
        lines.append("")
    lines.extend(["## Limitations", ""])
    for item in result["limitations"]:
        lines.append(f"- {item['message']}")
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(OUT_MD)


if __name__ == "__main__":
    main()
