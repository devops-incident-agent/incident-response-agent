from fastapi.testclient import TestClient

from demo_app.main import app

client = TestClient(app)


def test_health_ok(monkeypatch):
    monkeypatch.setenv("FAULT_MODE", "none")
    assert client.get("/health").json()["status"] == "ok"


def test_checkout_ok(monkeypatch):
    monkeypatch.setenv("FAULT_MODE", "none")
    response = client.post("/checkout", json={"items": [1, 2]})
    assert response.status_code == 200
    assert response.json()["total"] == 68.0


def test_errors_mode_returns_500(monkeypatch):
    monkeypatch.setenv("FAULT_MODE", "errors")
    codes = {client.post("/checkout", json={"items": [1]}).status_code for _ in range(40)}
    assert 500 in codes


def test_metrics_exposed():
    client.get("/products")
    body = client.get("/metrics/").text
    assert "http_requests_total" in body
    assert "http_request_duration_seconds" in body
