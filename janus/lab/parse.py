"""Stream-capped CSV parsing. Size is checked before the whole file is kept."""

from __future__ import annotations

import csv
import gzip
import io
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from janus.lab.canon import child_seed, sha256_bytes
from janus.lab.constants import MAX_BYTES, MAX_ROWS, PREVIEW_ROWS, SAMPLE_ABOVE
from janus.lab.errors import LabError

_PICKLE_SUFFIXES = (".pkl", ".pickle", ".joblib")


@dataclass
class ParsedTable:
    frame: pd.DataFrame
    sha256: str
    encoding: str
    n_rows_file: int
    preview: list[dict[str, str]]
    errors: list[dict[str, object]] = field(default_factory=list)
    sampled: bool = False
    sample_note: str | None = None
    filename: str = "upload.csv"


def read_bounded(chunks, max_bytes: int = MAX_BYTES) -> bytes:
    """Read an iterable of bytes and stop once the cap is crossed."""
    out = bytearray()
    for chunk in chunks:
        if not chunk:
            continue
        if len(out) + len(chunk) > max_bytes:
            raise LabError(f"File exceeds {max_bytes // (1024 * 1024)} MB.")
        out.extend(chunk)
    if not out:
        raise LabError("Uploaded file is empty.")
    return bytes(out)


def reject_pickle(data: bytes, filename: str) -> None:
    name = filename.lower()
    if name.endswith(_PICKLE_SUFFIXES):
        raise LabError("Pickle and joblib uploads are rejected. Use ONNX (.onnx) or skops (.skops).")
    if data[:1] == b"\x80" and not name.endswith((".csv", ".gz", ".txt")):
        raise LabError("This file looks like a pickle. Pickle and joblib uploads are rejected.")


def parse_csv_bytes(data: bytes, filename: str = "upload.csv", seed: int = 0) -> ParsedTable:
    reject_pickle(data, filename)
    if len(data) > MAX_BYTES:
        raise LabError(f"File exceeds {MAX_BYTES // (1024 * 1024)} MB.")
    file_hash = sha256_bytes(data)
    payload = data
    if filename.lower().endswith(".gz") or data[:2] == b"\x1f\x8b":
        payload = _gunzip(data)
        if len(payload) > MAX_BYTES:
            raise LabError(f"File exceeds {MAX_BYTES // (1024 * 1024)} MB after decompression.")
    text, encoding = decode_bytes(payload)
    header, rows, errors = _read_rows(text)
    n_file = len(rows)
    preview = [_row_dict(header, row) for row in rows[:PREVIEW_ROWS]]
    sampled = False
    note = None
    if n_file > SAMPLE_ABOVE:
        rng = np.random.Generator(np.random.PCG64(child_seed(seed, "row-sample")))
        chosen = np.sort(rng.choice(n_file, size=SAMPLE_ABOVE, replace=False))
        rows = [rows[int(i)] for i in chosen]
        sampled = True
        note = (
            f"The file has {n_file} rows. Above {SAMPLE_ABOVE} rows the engine "
            f"uses a seeded sample of {SAMPLE_ABOVE} rows."
        )
    frame = pd.DataFrame(rows, columns=header)
    frame = frame.replace({"": pd.NA})
    return ParsedTable(
        frame=frame,
        sha256=file_hash,
        encoding=encoding,
        n_rows_file=n_file,
        preview=preview,
        errors=errors[:50],
        sampled=sampled,
        sample_note=note,
        filename=filename,
    )


def decode_bytes(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def _gunzip(data: bytes) -> bytes:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
            return read_bounded(iter(lambda: handle.read(1024 * 1024), b""))
    except LabError:
        raise
    except Exception as exc:
        raise LabError("Could not decompress the gzip CSV.") from exc


def _read_rows(text: str) -> tuple[list[str], list[list[str]], list[dict[str, object]]]:
    reader = csv.reader(io.StringIO(text))
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise LabError("CSV is empty.") from exc
    header = _unique_header(raw_header)
    if not any(cell.strip() for cell in header):
        raise LabError("CSV header is empty.")
    width = len(header)
    rows: list[list[str]] = []
    errors: list[dict[str, object]] = []
    for line_no, row in enumerate(reader, start=2):
        if not row or (len(row) == 1 and row[0].strip() == ""):
            continue
        if len(row) != width:
            errors.append(
                {
                    "line": line_no,
                    "message": f"Expected {width} fields, found {len(row)}.",
                }
            )
            continue
        rows.append(row)
        if len(rows) > MAX_ROWS:
            raise LabError(f"CSV exceeds {MAX_ROWS} data rows.")
    if not rows and not errors:
        raise LabError("CSV has a header but no data rows.")
    if not rows:
        raise LabError("Every data row failed to parse. See the line numbers.")
    return header, rows, errors


def _unique_header(raw: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    header = []
    for index, cell in enumerate(raw):
        name = cell.strip() or f"column_{index + 1}"
        count = seen.get(name, 0)
        seen[name] = count + 1
        header.append(name if count == 0 else f"{name}_{count + 1}")
    return header


def _row_dict(header: list[str], row: list[str]) -> dict[str, str]:
    return {header[i]: row[i] for i in range(len(header))}
