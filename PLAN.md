# Crash-test your own data

## What is already here

Janus 0.3.1 (`janus/`, FastAPI in `janus/server.py`) is a credit-model integrity engine:

- Seeded audits in `janus/audits.py` and vectorised counterfactual search in `janus/counterfactual.py` (tied to the synthetic 13-feature scorecard and `janus/levers.py`).
- Statistical helpers worth reusing: `janus/validation/calibration.py` (ECE bins), `janus/validation/leakage.py` (univariate AUC ≥ 0.98), `janus/integrity/metrics.py` (numerator/denominator metrics), `janus/llm.py` (Anthropic tool-call, heuristic fallback, LLM never writes a figure).
- Run storage in `janus/storage.py` (`run_` + id, in-memory or sqlite, short TTL). No login system, so a private share link is out of scope.
- Upload path still accepts joblib/pickle for the old credit demo. The new lab must not.

The marketing site is a different repo (`project_janus`). This repo's `docs/` site is the recorded credit essay. The new stepper is a FastAPI page at `/app`, same process as the API.

## What this change adds

A self-serve lab: CSV in, confirmed schema, baseline battery plus hypotheses, `results.json` out. Same file and confirmed config produce byte-identical `results.json`. Agents propose words only. Numbers come from the lab engine. With no `ANTHROPIC_API_KEY`, heuristics and the baseline battery still run the whole flow.

The German Credit file is the real UCI Statlog set (dataset 144), not a generated stand-in.

## File by file

- `scripts/fetch_german_credit.py` — download UCI dataset 144. Stop if the download fails.
- `samples/german_credit/` — original `german.data`, `german.doc`, header CSV, `SOURCE.md`, documentation hints used only when the file hash matches.
- `janus/lab/stats.py` — bootstrap 95% CIs, stratified resampling, Benjamini–Hochberg.
- `janus/lab/parse.py`, `profile.py`, `pii.py` — stream-capped CSV/`.csv.gz`, types, sparklines, PII drop.
- `janus/lab/agents.py` — provider interface, Anthropic JSON tool-call with one retry, heuristic fallback, reporter digit check.
- `janus/lab/models.py`, `ssrf.py` — options A–D. ONNX and skops only. Reject pickle/joblib. Block private API hosts.
- `janus/lab/battery.py` and the family modules — gameability, invariance, group fairness, calibration (reuses ECE bins), proxy, data checks (reuses leakage flags).
- `janus/lab/runner.py`, `store.py`, `report.py`, `api.py` — seeded run id, 24h temp storage, delete-now, HTML/PDF/JSON/repro pack, `/app`.
- `janus/server.py` — mount the lab router before the optional docs static mount.
- `janus/lab/static/` — stepper. Opacity and transform only.
- `tests/test_lab_*.py`, `tests/e2e/test_lab_app.py` — formula fixtures, byte-identical rerun, Playwright, option A, pickle and SSRF.
- `README.md`, `RESULTS_SAMPLE.md` — run instructions and numbers copied out of `results.json`.

`project_janus` only gains a “Crash-test your own data →” link in the nav and the CTA scene. The scroll story is unchanged.
