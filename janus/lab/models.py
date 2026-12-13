"""How a run gets a decision.

A. A score or decision column already in the CSV.
B. ONNX or skops. Pickle and joblib are rejected.
C. An HTTPS endpoint, after the SSRF guard.
D. A reference gradient-boosted model and a logistic regression.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from janus.lab.constants import REFERENCE_LABEL
from janus.lab.errors import LabError, NeedsCallableModel
from janus.lab.parse import reject_pickle

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


@dataclass
class LabModel:
    kind: str
    label: str
    callable: bool
    features: list[str] = field(default_factory=list)
    auc: dict[str, float | None] = field(default_factory=dict)
    chosen: str | None = None
    predict: Callable[[pd.DataFrame], np.ndarray] | None = None
    query_budget: int = 0
    queries_used: int = 0

    def predict_proba(self, frame: pd.DataFrame) -> np.ndarray:
        if not self.callable or self.predict is None:
            raise NeedsCallableModel()
        scores = np.asarray(self.predict(frame), dtype=float)
        if scores.shape[0] != len(frame):
            raise LabError("The model returned a different number of scores than rows.")
        return scores


def make_target(series: pd.Series, positive: str | None, binarise: dict | None) -> np.ndarray:
    if binarise:
        values = pd.to_numeric(series, errors="coerce")
        threshold = float(binarise["threshold"])
        above = bool(binarise.get("positive_above", True))
        y = (values >= threshold) if above else (values <= threshold)
        if int(y.notna().sum()) < 2 or y.dropna().nunique() < 2:
            raise LabError("Binarising the target did not produce both classes.")
        return y.fillna(False).astype(int).to_numpy()
    if positive is None or str(positive) == "":
        raise LabError("Pick the positive class. v1 tests a binary target.")
    y = series.astype(str).fillna("") == str(positive)
    if y.nunique() < 2:
        raise LabError("The positive class does not split the target into both outcomes.")
    return y.astype(int).to_numpy()


def feature_plan(columns: list[dict]) -> tuple[list[dict], list[str]]:
    usable = []
    skipped = []
    allowed = {"actionable", "immutable", "protected", "possible_proxy"}
    for column in columns:
        if column["role"] not in allowed:
            continue
        if column["type"] in {"free_text", "id", "date"}:
            skipped.append(column["name"])
            continue
        usable.append(column)
    return usable, skipped


def fit_reference(frame: pd.DataFrame, y: np.ndarray, columns: list[dict], seed: int) -> dict[str, Any]:
    specs, skipped = feature_plan(columns)
    if len(specs) < 1:
        raise LabError("No usable feature columns remain after the confirmed roles.")
    if len(np.unique(y)) < 2:
        raise LabError("The target has one class, so a reference model cannot be trained.")
    names = [spec["name"] for spec in specs]
    numeric = [spec["name"] for spec in specs if spec["type"] in {"numeric", "boolean"}]
    categorical = [spec["name"] for spec in specs if spec["name"] not in numeric]
    try:
        index = np.arange(len(frame))
        train_idx, test_idx = train_test_split(index, test_size=0.25, random_state=int(seed), stratify=y)
    except ValueError as exc:
        raise LabError("The target is too rare to stratify a train/test split.") from exc
    train_idx = np.sort(train_idx)
    test_idx = np.sort(test_idx)
    fills = _fills(frame.iloc[train_idx], numeric, categorical)
    categories = _categories(frame, categorical)
    prepared = _prepare(frame, numeric, categorical, fills)
    y_train = y[train_idx]
    y_test = y[test_idx]
    fitted: dict[str, Any] = {}
    aucs: dict[str, float | None] = {}
    for name, clf in _classifiers(seed):
        pipe = Pipeline([("pre", _prefix(numeric, categorical, categories)), ("clf", clf)])
        pipe.fit(prepared.iloc[train_idx], y_train)
        scores = _positive_proba(pipe, prepared.iloc[test_idx])
        try:
            aucs[name] = float(roc_auc_score(y_test, scores))
        except ValueError:
            aucs[name] = None
        fitted[name] = pipe
    return {
        "pipes": fitted,
        "auc": aucs,
        "features": names,
        "numeric": numeric,
        "categorical": categorical,
        "fills": fills,
        "skipped": skipped,
        "n_train": int(len(train_idx)),
        "n_test": int(len(test_idx)),
        "label": REFERENCE_LABEL,
    }


def reference_model(bundle: dict[str, Any], chosen: str) -> LabModel:
    if chosen not in bundle["pipes"]:
        raise LabError("Pick the logistic regression or the gradient-boosted reference model.")
    pipe = bundle["pipes"][chosen]

    def predict(frame: pd.DataFrame) -> np.ndarray:
        prepared = _prepare(frame, bundle["numeric"], bundle["categorical"], bundle["fills"])
        return _positive_proba(pipe, prepared)

    return LabModel(
        kind="reference",
        label=REFERENCE_LABEL,
        callable=True,
        features=bundle["features"],
        auc=bundle["auc"],
        chosen=chosen,
        predict=predict,
    )


def column_model(frame: pd.DataFrame, column: str, value_kind: str, positive_decision: str | None) -> tuple[LabModel, np.ndarray | None, np.ndarray]:
    if column not in frame.columns:
        raise LabError(f"Column {column} is not in the file.")
    if value_kind == "decision":
        if positive_decision is None:
            raise LabError("Pick the value that means approved.")
        decisions = (frame[column].astype(str) == str(positive_decision)).to_numpy()
        model = LabModel(kind="column", label="Decisions already in the CSV", callable=False, chosen=column)
        return model, None, decisions.astype(bool)
    scores = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
    if np.isfinite(scores).sum() < 2:
        raise LabError("The score column is not numeric.")
    model = LabModel(kind="column", label="Scores already in the CSV", callable=False, chosen=column)
    return model, scores, np.zeros(len(frame), dtype=bool)


def load_model_file(data: bytes, filename: str, columns: list[dict]) -> LabModel:
    reject_pickle(data, filename)
    name = filename.lower()
    features = [column["name"] for column in feature_plan(columns)[0]]
    if name.endswith(".onnx"):
        return _onnx(data, features)
    if name.endswith(".skops"):
        return _skops(data, features)
    raise LabError("Upload an ONNX file (.onnx) or a skops file (.skops). Pickle and joblib are rejected.")


def _classifiers(seed: int) -> list[tuple[str, Any]]:
    logistic = LogisticRegression(max_iter=400, solver="lbfgs", random_state=int(seed))
    boosted = HistGradientBoostingClassifier(
        max_iter=60,
        learning_rate=0.08,
        max_depth=3,
        early_stopping=False,
        random_state=int(seed),
    )
    return [("logistic", logistic), ("gradient_boosting", boosted)]


def _prefix(numeric: list[str], categorical: list[str], categories: list[list[str]]) -> ColumnTransformer:
    transformers = []
    if numeric:
        transformers.append(("num", StandardScaler(), numeric))
    if categorical:
        transformers.append(
            (
                "cat",
                OneHotEncoder(categories=categories, handle_unknown="ignore", sparse_output=False),
                categorical,
            )
        )
    return ColumnTransformer(transformers, remainder="drop")


def _fills(frame: pd.DataFrame, numeric: list[str], categorical: list[str]) -> dict[str, Any]:
    fills: dict[str, Any] = {}
    for name in numeric:
        nums = pd.to_numeric(frame[name], errors="coerce")
        fills[name] = 0.0 if nums.notna().sum() == 0 else float(np.nanmedian(nums.to_numpy(dtype=float)))
    for name in categorical:
        text = frame[name].dropna().astype(str)
        if text.empty:
            fills[name] = ""
            continue
        counts = text.value_counts()
        top = counts.max()
        fills[name] = sorted(counts[counts == top].index.astype(str))[0]
    return fills


def _categories(frame: pd.DataFrame, categorical: list[str]) -> list[list[str]]:
    found = []
    for name in categorical:
        values = sorted({str(value) for value in frame[name].dropna().unique()})
        found.append(values or [""])
    return found


def _prepare(frame: pd.DataFrame, numeric: list[str], categorical: list[str], fills: dict[str, Any]) -> pd.DataFrame:
    data = {}
    for name in numeric:
        if name not in frame.columns:
            raise LabError(f"The model expected column {name}.")
        nums = pd.to_numeric(frame[name], errors="coerce")
        data[name] = nums.fillna(fills.get(name, 0.0)).astype(float)
    for name in categorical:
        if name not in frame.columns:
            raise LabError(f"The model expected column {name}.")
        text = frame[name].astype("string")
        text = text.fillna(str(fills.get(name, ""))).astype(str)
        data[name] = text
    ordered = numeric + categorical
    return pd.DataFrame(data, index=frame.index)[ordered]


def _positive_proba(pipe: Pipeline, frame: pd.DataFrame) -> np.ndarray:
    proba = pipe.predict_proba(frame)
    classes = list(pipe.named_steps["clf"].classes_)
    if 1 not in classes:
        raise LabError("The reference model did not learn the positive class.")
    return np.asarray(proba[:, classes.index(1)], dtype=float)


def _onnx(data: bytes, features: list[str]) -> LabModel:
    try:
        import onnxruntime as ort
    except Exception as exc:
        raise LabError("ONNX scoring needs onnxruntime, which is not installed in this environment.") from exc
    try:
        session = ort.InferenceSession(data, providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise LabError("Could not read that ONNX file.") from exc
    inputs = [item.name for item in session.get_inputs()]
    missing = [name for name in inputs if name not in features and name not in {"input", "float_input"}]
    # Validate named feature inputs against the confirmed schema when the graph uses feature names.
    named = [name for name in inputs if name in features]
    if inputs and not named and len(inputs) == 1:
        pass
    elif named and any(name not in features for name in named):
        raise LabError("The ONNX inputs do not match the confirmed columns.")
    if missing and not named and len(inputs) != 1:
        raise LabError(
            "The ONNX inputs do not match the confirmed columns: " + ", ".join(missing[:8])
        )

    def predict(frame: pd.DataFrame) -> np.ndarray:
        feed = {}
        if len(inputs) == 1 and inputs[0] not in frame.columns:
            nums = []
            for name in features:
                nums.append(pd.to_numeric(frame[name], errors="coerce").fillna(0).to_numpy(dtype=np.float32))
            feed[inputs[0]] = np.column_stack(nums) if nums else np.zeros((len(frame), 0), dtype=np.float32)
        else:
            for name in inputs:
                if name not in frame.columns:
                    raise LabError(f"The ONNX model expected column {name}.")
                feed[name] = pd.to_numeric(frame[name], errors="coerce").fillna(0).to_numpy(dtype=np.float32).reshape(-1, 1)
        raw = session.run(None, feed)[0]
        arr = np.asarray(raw, dtype=float)
        if arr.ndim == 2 and arr.shape[1] >= 2:
            return arr[:, 1]
        return arr.reshape(-1)

    return LabModel(kind="onnx", label="Uploaded ONNX model", callable=True, features=features, predict=predict)


def _skops(data: bytes, features: list[str]) -> LabModel:
    try:
        import skops.io as sio
    except Exception as exc:
        raise LabError("skops scoring needs the skops package, which is not installed in this environment.") from exc
    from io import BytesIO

    trusted = {
        "sklearn.pipeline.Pipeline",
        "sklearn.linear_model._logistic.LogisticRegression",
        "sklearn.ensemble._hist_gradient_boosting.gradient_boosting.HistGradientBoostingClassifier",
        "sklearn.preprocessing._encoders.OneHotEncoder",
        "sklearn.preprocessing._data.StandardScaler",
        "sklearn.compose._column_transformer.ColumnTransformer",
        "sklearn.impute._base.SimpleImputer",
        "numpy.ndarray",
        "numpy.dtype",
    }
    try:
        unknown = sio.get_untrusted_types(file=BytesIO(data))
    except Exception as exc:
        raise LabError("Could not read that skops file.") from exc
    refused = sorted(set(unknown) - trusted)
    if refused:
        raise LabError("The skops file contains types that are not in the trusted list.")
    try:
        estimator = sio.load(BytesIO(data), trusted=unknown)
    except Exception as exc:
        raise LabError("Could not load that skops file.") from exc
    if not hasattr(estimator, "predict_proba"):
        raise LabError("The skops model must implement predict_proba.")

    def predict(frame: pd.DataFrame) -> np.ndarray:
        proba = estimator.predict_proba(frame[features])
        arr = np.asarray(proba, dtype=float)
        if arr.ndim == 2 and arr.shape[1] >= 2:
            return arr[:, 1]
        return arr.reshape(-1)

    return LabModel(kind="skops", label="Uploaded skops model", callable=True, features=features, predict=predict)
