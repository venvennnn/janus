"""Uploads that must be refused before any model code runs."""

from fastapi.testclient import TestClient

from janus.lab.ssrf import assert_public_https
from janus.lab.errors import LabError
from janus.server import app


def test_pickle_upload_is_rejected():
    client = TestClient(app)
    response = client.post(
        "/api/lab/uploads",
        files={"file": ("model.pkl", b"\x80\x04\x95\x05\x00\x00\x00\x00\x00\x00N.", "application/octet-stream")},
    )
    assert response.status_code == 400
    assert "pickle" in response.json()["detail"].lower() or "joblib" in response.json()["detail"].lower()


def test_joblib_upload_is_rejected():
    client = TestClient(app)
    response = client.post(
        "/api/lab/uploads",
        files={"file": ("model.joblib", b"not-a-csv", "application/octet-stream")},
    )
    assert response.status_code == 400


def test_loopback_api_url_is_rejected():
    try:
        assert_public_https("https://127.0.0.1/score")
    except LabError as exc:
        assert "blocked" in str(exc).lower()
    else:
        raise AssertionError("127.0.0.1 was accepted")


def test_api_option_rejects_loopback_before_a_request():
    client = TestClient(app)
    created = client.post("/api/lab/uploads", data={"sample": "german_credit"})
    assert created.status_code == 200
    upload_id = created.json()["upload_id"]
    draft = client.post(f"/api/lab/uploads/{upload_id}/schema/draft")
    assert draft.status_code == 200
    confirmed = client.put(
        f"/api/lab/uploads/{upload_id}/schema",
        json={"columns": draft.json()["columns"]},
    )
    assert confirmed.status_code == 200
    response = client.put(
        f"/api/lab/uploads/{upload_id}/model",
        json={
            "kind": "api",
            "target": "class",
            "positive": "1",
            "url": "https://127.0.0.1/score",
            "auth_header": "Authorization: Bearer secret",
        },
    )
    assert response.status_code == 400
    assert "blocked" in response.json()["detail"].lower()
