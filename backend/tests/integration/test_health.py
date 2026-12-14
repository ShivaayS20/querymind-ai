"""GET /api/health checks both application engines against the configured database."""

from fastapi.testclient import TestClient

from app.main import app


def test_health_reports_both_engines_ok() -> None:
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "databases": {"app_rw": "ok", "analyst_ro": "ok"},
    }
