"""Download UCI Statlog (German Credit) dataset 144.

Stops if the download fails. Does not invent rows.
"""

from __future__ import annotations

import csv
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

URL = "https://archive.ics.uci.edu/static/public/144/statlog+german+credit+data.zip"
PAGE = "https://archive.ics.uci.edu/dataset/144/statlog+german+credit+data"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "samples" / "german_credit"

COLUMNS = [
    "checking_status",
    "duration",
    "credit_history",
    "purpose",
    "credit_amount",
    "savings_status",
    "employment",
    "installment_commitment",
    "personal_status_sex",
    "other_parties",
    "residence_since",
    "property_magnitude",
    "age",
    "other_payment_plans",
    "housing",
    "existing_credits",
    "job",
    "num_dependents",
    "own_telephone",
    "foreign_worker",
    "class",
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(URL, timeout=60) as resp:
            payload = resp.read()
    except Exception as exc:
        print(f"German Credit download failed: {exc}", file=sys.stderr)
        print(f"URL: {URL}", file=sys.stderr)
        sys.exit(1)
    if not payload:
        print("German Credit download failed: empty response", file=sys.stderr)
        sys.exit(1)
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
        data = archive.read("german.data")
        doc = archive.read("german.doc")
    except Exception as exc:
        print(f"German Credit download failed: bad archive ({exc})", file=sys.stderr)
        sys.exit(1)
    text = data.decode("ascii")
    rows = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != len(COLUMNS):
            print(
                f"German Credit download failed: line {line_no} has {len(parts)} fields",
                file=sys.stderr,
            )
            sys.exit(1)
        rows.append(parts)
    if len(rows) != 1000:
        print(f"German Credit download failed: expected 1000 rows, got {len(rows)}", file=sys.stderr)
        sys.exit(1)
    (OUT / "german.data").write_bytes(data)
    (OUT / "german.doc").write_bytes(doc)
    with (OUT / "german_credit.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    (OUT / "SOURCE.md").write_text(
        "\n".join(
            [
                "# Statlog (German Credit Data)",
                "",
                f"Source page: {PAGE}",
                f"Download: {URL}",
                "",
                "Licence: Creative Commons Attribution 4.0 International (CC BY 4.0).",
                "",
                "Citation: Hofmann, H. (1994). Statlog (German Credit Data). UCI Machine Learning Repository.",
                "",
                "`german.data` and `german.doc` are the archive files, unchanged.",
                "`german_credit.csv` is `german.data` with a header row of the documented attribute names.",
                "Cell values are not altered. The target column is `class` (1 = good, 2 = bad), from `german.doc`.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(f"Wrote {len(rows)} rows to {OUT}")


if __name__ == "__main__":
    main()
