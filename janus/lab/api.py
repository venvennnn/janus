"""HTTP API and the /app stepper."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from janus import __version__
from janus.lab.agents import enrich_schema, llm_on, plan_hypotheses
from janus.lab.battery import run_battery, threshold_for_base_rate
from janus.lab.constants import (
    DEFAULT_SEED,
    FAMILIES,
    MAX_BYTES,
    MAX_ROWS,
    N_BOOT,
    QUERY_BUDGET,
    REFERENCE_LABEL,
    SAMPLE_ABOVE,
)
from janus.lab.errors import LabError, RunCancelled
from janus.lab.hypotheses import enforce_hypothesis_rules
from janus.lab.models import column_model, fit_reference, load_model_file, make_target
from janus.lab.parse import parse_csv_bytes, reject_pickle
from janus.lab.profile import profile_frame
from janus.lab.report import html_report, pdf_report, repro_zip, results_bytes
from janus.lab.schema import apply_target, draft_columns, public_schema
from janus.lab.ssrf import assert_public_https
from janus.lab.store import STORE

router = APIRouter()
STATIC = Path(__file__).resolve().parent / "static"
SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "german_credit" / "german_credit.csv"


class SchemaBody(BaseModel):
    columns: list[dict]


class TrainBody(BaseModel):
    target: str
    positive: str | None = None
    binarise: dict | None = None
    seed: int = DEFAULT_SEED


class ModelBody(BaseModel):
    kind: str
    chosen: str | None = None
    column: str | None = None
    value_kind: str | None = None
    positive_decision: str | None = None
    threshold: float | None = None
    url: str | None = None
    score_path: str | None = None
    auth_header: str | None = None
    query_budget: int = QUERY_BUDGET
    seed: int = DEFAULT_SEED
    target: str
    positive: str | None = None
    binarise: dict | None = None


class HypothesisBody(BaseModel):
    hypotheses: list[dict] = Field(default_factory=list)


class RunBody(BaseModel):
    upload_id: str
    seed: int = DEFAULT_SEED


@router.get("/api/lab/meta")
def meta() -> dict:
    return {
        "engine_version": __version__,
        "llm": "anthropic" if llm_on() else "off",
        "default_seed": DEFAULT_SEED,
        "max_bytes": MAX_BYTES,
        "max_rows": MAX_ROWS,
        "sample_above": SAMPLE_ABOVE,
        "bootstrap_resamples": N_BOOT,
        "reference_label": REFERENCE_LABEL,
    }


@router.get("/app", response_class=HTMLResponse)
def app_page() -> HTMLResponse:
    return HTMLResponse((STATIC / "app.html").read_text(encoding="utf-8"))


@router.get("/app/app.css")
def app_css() -> Response:
    return Response((STATIC / "app.css").read_text(encoding="utf-8"), media_type="text/css")


@router.get("/app/app.js")
def app_js() -> Response:
    return Response((STATIC / "app.js").read_text(encoding="utf-8"), media_type="text/javascript")


@router.post("/api/lab/uploads")
async def create_upload(
    file: UploadFile | None = File(default=None),
    sample: str | None = Form(default=None),
    seed: int = Form(default=DEFAULT_SEED),
) -> dict:
    try:
        if sample:
            if sample != "german_credit":
                raise LabError("Unknown sample.")
            data = SAMPLE.read_bytes()
            filename = "german_credit.csv"
        elif file is None:
            raise LabError("Choose a CSV or the sample.")
        else:
            filename = file.filename or "upload.csv"
            data = await _bounded_upload(file)
            reject_pickle(data, filename)
        parsed = parse_csv_bytes(data, filename, seed=seed)
    except LabError as exc:
        raise HTTPException(400, str(exc)) from exc
    profile = profile_frame(parsed.frame)
    upload_id = STORE.new_id()
    STORE.put_upload(
        {
            "id": upload_id,
            "filename": filename,
            "sha256": parsed.sha256,
            "encoding": parsed.encoding,
            "frame": parsed.frame,
            "preview": parsed.preview,
            "errors": parsed.errors,
            "sampled": parsed.sampled,
            "sample_note": parsed.sample_note,
            "n_rows_file": parsed.n_rows_file,
            "profile": profile,
            "agent_log": [],
            "seed": seed,
        }
    )
    return _upload_view(STORE.upload(upload_id))


@router.get("/api/lab/uploads/{upload_id}")
def get_upload(upload_id: str) -> dict:
    return _upload_view(_need(upload_id))


@router.delete("/api/lab/uploads/{upload_id}")
def delete_upload(upload_id: str) -> dict:
    _need(upload_id)
    STORE.delete_upload(upload_id)
    return {"deleted": True}


@router.post("/api/lab/uploads/{upload_id}/save")
def save_upload(upload_id: str) -> dict:
    record = _need(upload_id)
    record["saved"] = True
    return {"saved": True}


@router.post("/api/lab/uploads/{upload_id}/schema/draft")
def schema_draft(upload_id: str) -> dict:
    record = _need(upload_id)
    columns, meta = draft_columns(record["profile"], record["sha256"])
    columns, entry = enrich_schema(columns, record["profile"])
    record["draft"] = columns
    record["draft_meta"] = meta
    record["agent_log"] = [item for item in record.get("agent_log", []) if item.get("agent") != "schema"]
    record["agent_log"].append(entry)
    return {"columns": columns, "meta": meta, "agent": entry}


@router.put("/api/lab/uploads/{upload_id}/schema")
def confirm_schema(upload_id: str, body: SchemaBody) -> dict:
    record = _need(upload_id)
    names = {column["name"] for column in record["profile"]["columns"]}
    try:
        columns = public_schema(body.columns)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    unknown = [column["name"] for column in columns if column["name"] not in names]
    if unknown or len(columns) != len(names):
        raise HTTPException(400, "Confirm every uploaded column, and only those columns.")
    record["confirmed"] = columns
    record["confirmed_version"] = int(record.get("confirmed_version") or 0) + 1
    from janus.lab.canon import digest

    return {"version": record["confirmed_version"], "schema_hash": digest(columns)}


@router.get("/api/lab/uploads/{upload_id}/values/{column}")
def column_values(upload_id: str, column: str) -> dict:
    record = _need(upload_id)
    frame = record["frame"]
    if column not in frame.columns:
        raise HTTPException(400, "That column is not in the file.")
    series = frame[column]
    uniques = [str(value) for value in series.dropna().astype(str).unique().tolist()]
    uniques = sorted(set(uniques))
    continuous = len(uniques) > 20
    meta = record.get("draft_meta") or {}
    suggested = meta.get("positive_value") if meta.get("positive_column") == column else None
    return {
        "values": uniques[:40],
        "n_unique": len(uniques),
        "continuous": continuous,
        "suggested_positive": suggested,
        "suggested_label": meta.get("positive_label") if suggested else None,
    }


@router.post("/api/lab/uploads/{upload_id}/model/train")
def train_reference(upload_id: str, body: TrainBody) -> dict:
    record = _need(upload_id)
    if not record.get("confirmed"):
        raise HTTPException(400, "Confirm the columns before training a reference model.")
    try:
        columns = apply_target(record["confirmed"], body.target)
        y = make_target(record["frame"][body.target], body.positive, body.binarise)
        bundle = fit_reference(record["frame"], y, columns, body.seed)
        from janus.lab.models import reference_model

        models = []
        for name in ("logistic", "gradient_boosting"):
            model = reference_model(bundle, name)
            scores = model.predict_proba(record["frame"])
            threshold = threshold_for_base_rate(scores, float(y.mean()))
            auc = bundle["auc"].get(name)
            models.append(
                {
                    "id": name,
                    "label": REFERENCE_LABEL,
                    "auc": auc,
                    "auc_text": "not computed" if auc is None else f"{auc:.3f}",
                    "threshold": threshold,
                }
            )
    except LabError as exc:
        raise HTTPException(400, str(exc)) from exc
    record["reference_preview"] = models
    record["target"] = body.target
    record["positive"] = body.positive
    record["binarise"] = body.binarise
    return {"label": REFERENCE_LABEL, "models": models}


@router.put("/api/lab/uploads/{upload_id}/model")
async def configure_model(upload_id: str, body: ModelBody) -> dict:
    record = _need(upload_id)
    if not record.get("confirmed"):
        raise HTTPException(400, "Confirm the columns first.")
    if body.kind == "api":
        if not body.url:
            raise HTTPException(400, "Enter the model API URL.")
        try:
            assert_public_https(body.url)
        except LabError as exc:
            raise HTTPException(400, str(exc)) from exc
        STORE.set_secret(upload_id, body.auth_header)
    elif body.kind in {"onnx", "skops", "reference", "column"}:
        STORE.set_secret(upload_id, None)
    else:
        raise HTTPException(400, "Unknown model option.")
    record["model"] = body.model_dump(exclude={"auth_header"})
    record["target"] = body.target
    record["positive"] = body.positive
    record["binarise"] = body.binarise
    return {"ok": True, "kind": body.kind, "label": REFERENCE_LABEL if body.kind == "reference" else body.kind}


@router.post("/api/lab/uploads/{upload_id}/model/file")
async def upload_model_file(upload_id: str, file: UploadFile = File(...)) -> dict:
    record = _need(upload_id)
    if not record.get("confirmed"):
        raise HTTPException(400, "Confirm the columns first.")
    data = await _bounded_upload(file)
    try:
        model = load_model_file(data, file.filename or "model.onnx", record["confirmed"])
    except LabError as exc:
        raise HTTPException(400, str(exc)) from exc
    record["model_object"] = model
    record["model_file"] = file.filename
    return {"ok": True, "label": model.label, "kind": model.kind}


@router.post("/api/lab/uploads/{upload_id}/hypotheses")
def draft_hypotheses(upload_id: str) -> dict:
    record = _need(upload_id)
    if not record.get("confirmed") or not record.get("model"):
        raise HTTPException(400, "Confirm the columns and the model first.")
    summary = {
        "kind": record["model"].get("kind"),
        "label": REFERENCE_LABEL if record["model"].get("kind") == "reference" else record["model"].get("kind"),
        "callable": record["model"].get("kind") != "column",
    }
    hypotheses, logs = plan_hypotheses(record["confirmed"], summary)
    record["hypotheses"] = hypotheses
    record["agent_log"] = [item for item in record.get("agent_log", []) if item.get("agent") not in {"planner", "critic"}]
    record["agent_log"].extend(logs)
    return {"hypotheses": hypotheses}


@router.put("/api/lab/uploads/{upload_id}/hypotheses")
def save_hypotheses(upload_id: str, body: HypothesisBody) -> dict:
    record = _need(upload_id)
    if not record.get("confirmed"):
        raise HTTPException(400, "Confirm the columns first.")
    record["hypotheses"] = enforce_hypothesis_rules(body.hypotheses, record["confirmed"])
    return {"hypotheses": record["hypotheses"]}


@router.post("/api/lab/runs")
def start_run(body: RunBody) -> dict:
    record = _need(body.upload_id)
    if not record.get("confirmed") or not record.get("model") or not record.get("hypotheses"):
        raise HTTPException(400, "Confirm the columns, model, and hypotheses first.")
    job_id = STORE.new_id()
    progress = {
        "id": job_id,
        "upload_id": record["id"],
        "status": "running",
        "families": {name: "pending" for name in FAMILIES},
        "done": 0,
        "total": len(FAMILIES),
        "eta_seconds": None,
        "started": time.time(),
        "error": None,
        "run_id": None,
    }
    event = threading.Event()
    with STORE.lock:
        STORE.runs[job_id] = progress
        STORE.cancel[job_id] = event

    def worker() -> None:
        try:
            def on_progress(name: str, state: str) -> None:
                progress["families"][name] = state
                done = sum(1 for value in progress["families"].values() if value == "done")
                progress["done"] = done
                elapsed = time.time() - progress["started"]
                if done and done < progress["total"]:
                    progress["eta_seconds"] = round(elapsed / done * (progress["total"] - done), 1)

            config = _run_config(record, body.seed)
            result = run_battery(
                record["frame"],
                config,
                seed=body.seed,
                input_hash=record["sha256"],
                on_progress=on_progress,
                cancel=event,
            )
            progress["results"] = result
            progress["run_id"] = result["run_id"]
            progress["status"] = "done"
            with STORE.lock:
                STORE.runs[result["run_id"]] = progress
        except RunCancelled:
            progress["status"] = "cancelled"
        except Exception as exc:
            progress["status"] = "error"
            progress["error"] = str(exc)

    threading.Thread(target=worker, daemon=True).start()
    return {"job_id": job_id}


@router.get("/api/lab/runs/{job_id}")
def get_run(job_id: str) -> dict:
    progress = _job(job_id)
    view = {
        "id": progress["id"],
        "status": progress["status"],
        "families": progress["families"],
        "done": progress["done"],
        "total": progress["total"],
        "eta_seconds": progress.get("eta_seconds"),
        "error": progress.get("error"),
        "run_id": progress.get("run_id"),
    }
    if progress.get("status") == "done":
        view["results"] = progress.get("results")
    return view


@router.post("/api/lab/runs/{job_id}/cancel")
def cancel_run(job_id: str) -> dict:
    event = STORE.cancel.get(job_id)
    if event is None:
        raise HTTPException(404, "Run not found.")
    event.set()
    return {"cancelling": True}


@router.get("/api/lab/runs/{run_id}/results.json")
def download_json(run_id: str) -> Response:
    payload = _results(run_id)
    return Response(results_bytes(payload), media_type="application/json")


@router.get("/api/lab/runs/{run_id}/report.html")
def download_html(run_id: str) -> HTMLResponse:
    return HTMLResponse(html_report(_results(run_id)))


@router.get("/api/lab/runs/{run_id}/report.pdf")
def download_pdf(run_id: str) -> Response:
    return Response(pdf_report(_results(run_id)), media_type="application/pdf")


@router.get("/api/lab/runs/{run_id}/repro.zip")
def download_zip(run_id: str) -> Response:
    return Response(repro_zip(_results(run_id)), media_type="application/zip")


def _need(upload_id: str) -> dict:
    record = STORE.upload(upload_id)
    if record is None:
        raise HTTPException(404, "Upload not found. It may have been deleted.")
    return record


def _job(job_id: str) -> dict:
    with STORE.lock:
        progress = STORE.runs.get(job_id)
    if progress is None:
        raise HTTPException(404, "Run not found.")
    return progress


def _results(run_id: str) -> dict:
    progress = _job(run_id)
    if not progress.get("results"):
        raise HTTPException(404, "Results are not ready.")
    return progress["results"]


def _upload_view(record: dict | None) -> dict:
    if record is None:
        raise HTTPException(404, "Upload not found.")
    profile = record["profile"]
    return {
        "upload_id": record["id"],
        "filename": record["filename"],
        "sha256": record["sha256"],
        "encoding": record["encoding"],
        "n_rows": profile["n_rows"],
        "n_columns": profile["n_columns"],
        "n_rows_file": record["n_rows_file"],
        "preview": record["preview"],
        "errors": record["errors"],
        "sampled": record["sampled"],
        "sample_note": record["sample_note"],
        "profile": profile,
        "saved": record.get("saved", False),
    }


def _run_config(record: dict, seed: int) -> dict:
    model = dict(record["model"])
    kind = model["kind"]
    sampling = None
    if record.get("sampled"):
        sampling = {"note": record.get("sample_note"), "n_before": record.get("n_rows_file"), "n_after": record["profile"]["n_rows"]}
    config = {
        "columns": apply_target(record["confirmed"], record["target"]),
        "target": record["target"],
        "positive": record.get("positive"),
        "binarise": record.get("binarise"),
        "model": {
            "kind": kind,
            "chosen": model.get("chosen"),
            "column": model.get("column"),
            "value_kind": model.get("value_kind"),
            "positive_decision": model.get("positive_decision"),
        },
        "threshold": model.get("threshold"),
        "threshold_rule": "user confirmed" if model.get("threshold") is not None else None,
        "hypotheses": record.get("hypotheses") or [],
        "n_boot": N_BOOT,
        "sampling": sampling,
        "agent_log": [
            {
                "agent": item.get("agent"),
                "model": item.get("model"),
                "prompt_hash": item.get("prompt_hash"),
                "input_tokens": item.get("input_tokens", 0),
                "output_tokens": item.get("output_tokens", 0),
                "latency_ms": 0 if item.get("model") == "heuristic" else item.get("latency_ms", 0),
            }
            for item in record.get("agent_log") or []
        ],
        "seed": seed,
    }
    if kind in {"onnx", "skops"}:
        if record.get("model_object") is None:
            raise LabError("Upload the model file before running.")
        config["_model"] = record["model_object"]
    if kind == "api":
        config["_model"] = _api_model(record, model)
    if kind == "column":
        config["model"]["column"] = model.get("column")
        config["model"]["value_kind"] = model.get("value_kind") or "score"
    return config


def _api_model(record: dict, model: dict):
    """HTTPS scorer. The auth header is read from memory and not stored on the model."""
    import httpx

    from janus.lab.models import LabModel

    url = assert_public_https(model["url"])
    header = STORE.secret(record["id"])
    budget = int(model.get("query_budget") or QUERY_BUDGET)
    score_path = model.get("score_path") or "score"
    lab = LabModel(kind="api", label="Remote model API", callable=True, query_budget=budget)

    def predict(frame):
        if lab.queries_used + len(frame) > budget:
            raise LabError("The API query budget is exhausted.")
        rows = frame.to_dict(orient="records")
        headers = {"content-type": "application/json"}
        if header:
            name, _, value = header.partition(":")
            headers[name.strip()] = value.strip()
        scores = []
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            for row in rows:
                safe = {}
                for key, value in row.items():
                    if value is None or (isinstance(value, float) and value != value):
                        safe[key] = None
                    else:
                        safe[key] = value if isinstance(value, (int, float)) else str(value)
                response = client.post(url, json={"row": safe}, headers=headers)
                lab.queries_used += 1
                if response.status_code >= 400:
                    raise LabError(f"The model API returned status {response.status_code}.")
                body = response.json()
                cursor = body
                for part in score_path.split("."):
                    cursor = cursor[part]
                scores.append(float(cursor))
        return scores

    lab.predict = predict
    return lab


async def _bounded_upload(file: UploadFile) -> bytes:
    chunks = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BYTES:
            raise LabError(f"File exceeds {MAX_BYTES // (1024 * 1024)} MB.")
        chunks.append(chunk)
    if not chunks:
        raise LabError("Uploaded file is empty.")
    return b"".join(chunks)
