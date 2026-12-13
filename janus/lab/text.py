"""Format engine numbers and fill report placeholders.

An LLM may write {{keys}}. This module is the only place those keys become digits.
"""

from __future__ import annotations

import re
from typing import Any

_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
_DIGIT = re.compile(r"\d")


def fmt_num(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "not computed"
    return f"{float(value):.{digits}f}"


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "not computed"
    return f"{float(value) * 100:.1f}%"


def fmt_ci(low: float | None, high: float | None, *, percent: bool = False) -> str:
    if low is None or high is None:
        return "not computed"
    if percent:
        return f"{fmt_pct(low)} to {fmt_pct(high)}"
    return f"{fmt_num(low)} to {fmt_num(high)}"


def lookup(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def stray_digits(template: str) -> bool:
    """True when the template contains a digit outside a placeholder."""
    blanked = _PLACEHOLDER.sub("", template)
    return _DIGIT.search(blanked) is not None


def fill(template: str, payload: dict[str, Any]) -> str:
    if stray_digits(template):
        raise ValueError("Report text has a digit that is not a placeholder.")

    def replace(match: re.Match[str]) -> str:
        value = lookup(payload, match.group(1))
        if value is None:
            return "not computed"
        return str(value)

    return _PLACEHOLDER.sub(replace, template)
