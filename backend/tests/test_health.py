from uuid import UUID

from fastapi.testclient import TestClient


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    UUID(response.headers["X-Request-ID"])


def test_readyz(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"application": "ok", "database": "disabled", "semantic": "disabled"},
    }


def test_valid_request_id_is_preserved(client: TestClient) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": "client-request-42"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "client-request-42"


def test_invalid_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": "invalid request id"})
    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert request_id != "invalid request id"
    UUID(request_id)


def test_readyz_reports_semantic_store_failure(client: TestClient) -> None:
    from copilot_api.infrastructure.semantic.qdrant import VectorStoreTemporaryError

    class UnavailableStore:
        async def healthcheck(self) -> None:
            raise VectorStoreTemporaryError("synthetic outage")

    client.app.state.settings.semantic_enabled = True
    client.app.state.semantic_store = UnavailableStore()
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"application": "ok", "database": "disabled", "semantic": "error"},
    }
