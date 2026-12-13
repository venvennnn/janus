"""Flag likely PII. Default action is to drop the column from the engine."""

from __future__ import annotations

import re

import pandas as pd

_EMAIL = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
_PHONE = re.compile(r"(?:\+\d{1,3}[\s.\-]?)?(?:\(?\d{2,4}\)?[\s.\-]?)?\d{3}[\s.\-]?\d{4}\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_LONG_ID = re.compile(r"\b\d{9,12}\b")
_ADDRESS = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.]+\s+(?:street|st|road|rd|avenue|ave|lane|ln|boulevard|blvd|drive|dr)\b",
    re.I,
)
_NAME_COL = re.compile(r"(^|_)(full_?name|first_?name|last_?name|surname|given_?name|applicant_name)($|_)", re.I)


def flag_pii(name: str, values: pd.Series) -> dict | None:
    text = values.dropna().astype(str)
    if text.empty:
        return None
    sample = text.head(400)
    email_rate = float(sample.map(lambda v: bool(_EMAIL.search(v))).mean())
    phone_rate = float(sample.map(lambda v: bool(_PHONE.search(v))).mean())
    ssn_rate = float(sample.map(lambda v: bool(_SSN.search(v))).mean())
    address_rate = float(sample.map(lambda v: bool(_ADDRESS.search(v))).mean())
    reasons = []
    if email_rate >= 0.2:
        reasons.append("email addresses")
    if phone_rate >= 0.2:
        reasons.append("phone numbers")
    if ssn_rate >= 0.05 or (ssn_rate > 0 and "ssn" in name.lower()):
        reasons.append("national-id style numbers")
    if address_rate >= 0.2 or any(token in name.lower() for token in ("address", "street")):
        if address_rate >= 0.05 or "address" in name.lower() or "street" in name.lower():
            reasons.append("street addresses")
    if _NAME_COL.search(name) or name.lower() in {"name", "fullname"}:
        wordy = float(sample.map(_looks_like_name).mean())
        if wordy >= 0.5:
            reasons.append("personal names")
    if not reasons and _LONG_ID.search(name) is None:
        long_rate = float(sample.map(lambda v: bool(_LONG_ID.fullmatch(v.strip()))).mean())
        if long_rate >= 0.5 and any(token in name.lower() for token in ("ssn", "nin", "national", "passport")):
            reasons.append("national-id style numbers")
    if not reasons:
        return None
    return {"column": name, "reasons": reasons, "action": "drop"}


def _looks_like_name(value: str) -> bool:
    parts = re.findall(r"[A-Za-z][A-Za-z'\-]{1,}", value)
    return 1 <= len(parts) <= 3 and not any(ch.isdigit() for ch in value)
