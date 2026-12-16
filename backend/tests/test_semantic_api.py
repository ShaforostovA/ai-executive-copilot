from uuid import UUID

from fastapi.testclient import TestClient

from copilot_api.core.config import Settings
from copilot_api.main import create_app
from copilot_api.schemas.auth import Principal
from copilot_api.services.dependencies import get_current_principal

PRINCIPAL = Principal(
    user_id=UUID("22222222-2222-4222-8222-222222222222"),
    organization_id=UUID("11111111-1111-4111-8111-111111111111"),
    organization_slug="demo",
    email="demo@example.test",
)


def semantic_client(
    enabled: bool = True, authorized: bool = True, assistant: bool = False
) -> TestClient:
    settings = Settings(
        _env_file=None,
        environment="test",
        use_demo_repository=True,
        session_cookie_secure=False,
        semantic_enabled=enabled,
        semantic_use_mock_providers=True,
        assistant_enabled=assistant,
        assistant_use_mock_provider=assistant,
    )
    application = create_app(settings)
    if authorized:
        application.dependency_overrides[get_current_principal] = lambda: PRINCIPAL
    return TestClient(application, headers={"Origin": "http://testserver"})


def test_semantic_index_and_search_api() -> None:
    with semantic_client() as client:
        indexed = client.post("/api/v1/semantic/index", json={"mode": "incremental"})
        assert indexed.status_code == 200
        assert indexed.json()["source_documents"] == 1
        assert indexed.json()["indexed_documents"] == 1
        assert indexed.json()["data_origin"] == "DEMO"

        replay = client.post("/api/v1/semantic/index", json={"mode": "rebuild"})
        assert replay.status_code == 200
        assert replay.json()["deleted_vectors"] == 1
        assert replay.json()["indexed_vectors"] == 1

        response = client.post(
            "/api/v1/semantic/search",
            json={"query": "budget approval", "source_types": ["email"], "limit": 1},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["data_origin"] == "DEMO"
        assert len(payload["results"]) == 1
        result = payload["results"][0]
        assert result["source_id"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        assert result["title"] == "DEMO: Budget approval required"
        assert "Synthetic message" in result["snippet"]


def test_semantic_api_auth_disabled_and_validation() -> None:
    with semantic_client(authorized=False) as client:
        assert client.post("/api/v1/semantic/search", json={"query": "budget"}).status_code == 401

    with semantic_client(enabled=False) as client:
        assert client.post("/api/v1/semantic/search", json={"query": "budget"}).status_code == 503

    with semantic_client() as client:
        assert client.post("/api/v1/semantic/search", json={"query": "  "}).status_code == 422
        assert (
            client.post(
                "/api/v1/semantic/search",
                json={"query": "budget", "unexpected": True},
            ).status_code
            == 422
        )


def test_assistant_chat_api_and_completion_budget() -> None:
    with semantic_client(assistant=True) as client:
        assert (
            client.post("/api/v1/semantic/index", json={"mode": "incremental"}).status_code == 200
        )
        first = client.post(
            "/api/v1/assistant/chat",
            json={"question": "Какие письма требуют внимания?"},
        )
        assert first.status_code == 200
        payload = first.json()
        assert payload["data_origin"] == "DEMO"
        assert not payload["insufficient_context"]
        assert not payload["history_persisted"]
        assert payload["citations"][0]["source_id"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

        follow_up = client.post(
            "/api/v1/assistant/chat",
            json={"question": "А какой срок?", "conversation_id": payload["conversation_id"]},
        )
        assert follow_up.status_code == 200
        assert follow_up.json()["conversation_id"] == payload["conversation_id"]

        listed = client.get("/api/v1/assistant/conversations")
        assert listed.status_code == 200
        assert listed.json()[0]["message_count"] == 4
        assert "письма" in listed.json()[0]["preview"]
        restored = client.get(f"/api/v1/assistant/conversations/{payload['conversation_id']}")
        assert restored.status_code == 200
        assert len(restored.json()["messages"]) == 4
        deleted = client.delete(f"/api/v1/assistant/conversations/{payload['conversation_id']}")
        assert deleted.status_code == 204
        assert (
            client.get(f"/api/v1/assistant/conversations/{payload['conversation_id']}").status_code
            == 404
        )
        assert client.get("/api/v1/assistant/conversations").json() == []

        insufficient = client.post(
            "/api/v1/assistant/chat",
            json={"question": "Какая погода в Сочи?"},
        )
        assert insufficient.status_code == 200
        assert insufficient.json()["insufficient_context"]
        assert insufficient.json()["citations"] == []

        unknown = client.post(
            "/api/v1/assistant/chat",
            json={
                "question": "Недоступный диалог",
                "conversation_id": "99999999-9999-4999-8999-999999999999",
            },
        )
        assert unknown.status_code == 404

        client.app.state.assistant_memory_budget.daily_limit = 0
        limited = client.post(
            "/api/v1/assistant/chat",
            json={"question": "Какие письма требуют внимания?"},
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["message"] == "Assistant request limit exceeded."


def test_assistant_api_auth_and_disabled_state() -> None:
    with semantic_client(authorized=False, assistant=True) as client:
        assert client.post("/api/v1/assistant/chat", json={"question": "Вопрос"}).status_code == 401
    with semantic_client(assistant=False) as client:
        assert client.post("/api/v1/assistant/chat", json={"question": "Вопрос"}).status_code == 503
