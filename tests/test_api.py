from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import get_binding_service


def test_bind_and_get_by_id(monkeypatch, tmp_path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db")
    monkeypatch.setattr("app.main.get_settings", lambda: settings)

    from app.main import create_app

    app = create_app()

    calls = []

    class FakeService:
        def start_bind(self, user_id: int) -> None:
            calls.append(user_id)

    app.dependency_overrides[get_binding_service] = lambda: FakeService()

    with TestClient(app) as client:
        resp = client.post(
            "/api/users/bind",
            json={"full_name": "Иванов Иван", "phone": "+79990000001", "permissions": ["INCOME_LIST"]},
        )
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "PENDING"
        assert body["user_id"] > 0
        assert calls == [body["user_id"]]

        resp2 = client.get(f"/api/users/by-id/{body['user_id']}")
        assert resp2.status_code == 200
        assert resp2.json()["full_name"] == "Иванов Иван"

        bad = client.post(
            "/api/users/bind",
            json={"full_name": "Иванов Иван", "phone": "+79990000001", "permissions": ["NOPE"]},
        )
        assert bad.status_code == 422
