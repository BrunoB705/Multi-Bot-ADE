from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz_returns_ok_without_focus_branding() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "focus" not in payload["app"].lower()
