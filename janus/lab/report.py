"""Downloads. Every figure is copied from results.json."""

from __future__ import annotations

import html
import io
import json
import zipfile
from typing import Any

from janus.lab.canon import dumps


def results_bytes(payload: dict) -> bytes:
    return (dumps(payload) + "\n").encode("ascii")


def html_report(payload: dict) -> str:
    cards = "".join(_card(card) for card in payload.get("verdicts") or [])
    sections = []
    for key, text in (payload.get("sections") or {}).items():
        sections.append(f"<section><h2>{html.escape(key.replace('_', ' '))}</h2><p>{html.escape(str(text))}</p></section>")
    rows = []
    for item in payload.get("hypotheses") or []:
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(str(item.get("id"))),
                html.escape(str(item.get("verdict"))),
                html.escape(str(item.get("statistic_text"))),
                html.escape(str(item.get("ci_text"))),
                html.escape(str(item.get("statement") or "")),
            )
        )
    limits = "".join(f"<li>{html.escape(str(item.get('message')))}</li>" for item in payload.get("limitations") or [])
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Janus crash test {html.escape(str(payload.get("run_id")))}</title>
<style>
body{{margin:0;background:#04050A;color:#fff;font-family:Geist,sans-serif;padding:48px}}
h1{{font-weight:500;letter-spacing:-.03em}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}}
.card{{border:1px solid #1C2230;border-radius:16px;padding:20px;background:#090C12}}
.card b{{display:block;font-size:40px;font-weight:400;margin:8px 0}}
table{{width:100%;border-collapse:collapse}}
td,th{{text-align:left;padding:8px 0;border-bottom:1px solid #1C2230;vertical-align:top}}
.muted{{color:#8A93A6}}
</style></head><body>
<p class="muted">Janus {html.escape(str(payload.get("engine_version")))} · {html.escape(str(payload.get("run_id")))}</p>
<h1>Crash test</h1>
<div class="cards">{cards}</div>
{''.join(sections)}
<h2>Examples</h2>
{_examples(payload)}
<h2>Hypotheses</h2>
<table><thead><tr><th>Id</th><th>Verdict</th><th>Statistic</th><th>Interval</th><th>Statement</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<h2>Limitations</h2><ul>{limits}</ul>
</body></html>"""


def pdf_report(payload: dict) -> bytes:
    lines = [
        f"Janus crash test {payload.get('run_id')}",
        f"Engine {payload.get('engine_version')}  seed {payload.get('seed')}",
        f"Input {payload.get('input_hash')}",
        f"Config {payload.get('config_hash')}",
        "",
    ]
    for card in payload.get("verdicts") or []:
        lines.append(f"{card.get('id')}: {card.get('display')}  {card.get('badge')}")
        lines.append(f"  {card.get('meaning')}")
        lines.append(f"  interval {card.get('ci_text')}  {card.get('threshold_text')}")
    lines.append("")
    for key, text in (payload.get("sections") or {}).items():
        lines.append(key)
        lines.extend(_wrap(str(text), 90))
        lines.append("")
    for item in payload.get("limitations") or []:
        lines.extend(_wrap(str(item.get("message")), 90))
    return _pdf(lines)


def repro_zip(payload: dict) -> bytes:
    config = {
        "schema_version": payload.get("schema_version"),
        "engine_version": payload.get("engine_version"),
        "seed": payload.get("seed"),
        "input_hash": payload.get("input_hash"),
        "config_hash": payload.get("config_hash"),
        "run_id": payload.get("run_id"),
    }
    instructions = "\n".join(
        [
            "Reproduce this crash test",
            "",
            "1. Install Janus and start the lab: uvicorn janus.server:app --port 8000",
            "2. Upload the same file. Its sha256 must match input_hash.txt.",
            "3. Confirm the same schema, target, positive class, model option, and threshold.",
            "4. Use the same seed.",
            "5. results.json from the two runs should be byte-identical.",
            "",
            "The engine computes every number. Agents only write words.",
            "Uploads are kept in temp storage and deleted after 24 hours unless the run is saved.",
            "",
        ]
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config.json", json.dumps(config, indent=2, sort_keys=True))
        archive.writestr("seed.txt", str(payload.get("seed")) + "\n")
        archive.writestr("engine_version.txt", str(payload.get("engine_version")) + "\n")
        archive.writestr("input_hash.txt", str(payload.get("input_hash")) + "\n")
        archive.writestr("HOW_TO_RERUN.txt", instructions)
        archive.writestr("results.json", results_bytes(payload))
    return buffer.getvalue()


def _examples(payload: dict) -> str:
    blocks = []
    for name, family in (payload.get("families") or {}).items():
        lines = [_example_line(item) for item in (family.get("examples") or [])[:3]]
        for column in family.get("columns") or []:
            lines.extend(_example_line(item) for item in (column.get("examples") or [])[:3])
        kept = [line for line in lines if line]
        if not kept:
            continue
        items = "".join(f"<li>{html.escape(line)}</li>" for line in kept[:6])
        blocks.append(f"<h3>{html.escape(str(name))}</h3><ul>{items}</ul>")
    return "".join(blocks) or "<p class='muted'>not computed</p>"


def _example_line(example: dict) -> str:
    before = example.get("before")
    after = example.get("after")
    if isinstance(before, dict):
        parts = []
        for key, value in before.items():
            later = "" if not isinstance(after, dict) else after.get(key, "")
            parts.append(f"{key} {value} → {later}")
        return " · ".join(parts)
    if before is None:
        return ""
    return f"{before} → {'' if after is None else after}"


def _card(card: dict) -> str:
    return (
        f"<article class='card'><span>{html.escape(str(card.get('badge')))}</span>"
        f"<b>{html.escape(str(card.get('display')))}</b>"
        f"<p>{html.escape(str(card.get('meaning')))}</p>"
        f"<p class='muted'>Interval {html.escape(str(card.get('ci_text')))}. "
        f"{html.escape(str(card.get('threshold_text')))}</p></article>"
    )


def _wrap(text: str, width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else current + " " + word
        if len(trial) > width:
            if current:
                lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines or [""]


def _pdf(lines: list[str]) -> bytes:
    safe = []
    for line in lines:
        encoded = line.encode("latin-1", "replace").decode("latin-1")
        safe.append(encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)"))
    pages = [safe[i : i + 46] for i in range(0, len(safe), 46)] or [[""]]
    objects: list[bytes] = []

    def add(body: str | bytes) -> int:
        data = body if isinstance(body, bytes) else body.encode("latin-1")
        objects.append(data)
        return len(objects)

    font_id = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids = []
    content_ids = []
    for page in pages:
        commands = ["BT", "/F1 11 Tf", "50 780 Td", "14 TL"]
        for line in page:
            commands.append(f"({line}) Tj")
            commands.append("T*")
        commands.append("ET")
        stream = "\n".join(commands).encode("latin-1")
        content_ids.append(
            add(b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream")
        )
    for content_id in content_ids:
        page_ids.append(
            add(
                f"<< /Type /Page /Parent PAGES /MediaBox [0 0 612 792] "
                f"/Contents {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
            )
        )
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    pages_id = add(f"<< /Type /Pages /Count {len(page_ids)} /Kids [{kids}] >>")
    # Parent references use the word PAGES as a placeholder; rewrite to the real id.
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    for index, body in enumerate(objects, start=1):
        if b"/Parent PAGES" in body:
            objects[index - 1] = body.replace(b"PAGES", str(pages_id).encode("ascii"))
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)
