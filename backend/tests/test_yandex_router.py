import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from copilot_api.infrastructure.database.repository import AIRequestLimitError
from copilot_api.infrastructure.gigachat.errors import (
    GigaChatRateLimitError,
    GigaChatTimeoutError,
)
from copilot_api.infrastructure.yandex_imap import (
    YandexIMAPAuthenticationError,
    YandexIMAPError,
)
from copilot_api.routers import yandex
from copilot_api.services.dependencies import get_analysis_provider
from copilot_api.services.workflow import AnalysisWorkflowError
from copilot_api.services.yandex_mail import YandexIntegrationError


def test_yandex_sync_requires_enabled_live_ai(client: TestClient) -> None:
    response = client.post("/api/v1/integrations/yandex/sync")

    assert response.status_code == 503
    assert response.json()["error"]["message"] == "LIVE AI is disabled."


class FailingYandexService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def sync(self, principal, workflow):
        raise self.error


@pytest.mark.parametrize(
    ("error", "status_code", "message"),
    [
        (
            GigaChatTimeoutError("Synthetic timeout"),
            503,
            "Analysis provider could not produce a validated result.",
        ),
        (
            AnalysisWorkflowError("Synthetic invalid result"),
            503,
            "Analysis provider could not produce a validated result.",
        ),
        (
            GigaChatRateLimitError("Synthetic rate limit"),
            429,
            "Analysis request limit exceeded.",
        ),
        (
            AIRequestLimitError("Synthetic budget"),
            429,
            "Analysis request limit exceeded.",
        ),
        (
            YandexIMAPAuthenticationError("Synthetic IMAP auth"),
            502,
            "Mailbox authentication failed.",
        ),
        (
            YandexIMAPError("Synthetic IMAP network"),
            503,
            "Mailbox synchronization failed.",
        ),
        (
            YandexIntegrationError("Synthetic disconnected"),
            503,
            "Mailbox synchronization failed.",
        ),
    ],
)
def test_yandex_sync_maps_typed_errors(
    app: FastAPI,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status_code: int,
    message: str,
) -> None:
    app.dependency_overrides[get_analysis_provider] = lambda: object()
    monkeypatch.setattr(
        yandex,
        "_service",
        lambda request, session: FailingYandexService(error),
    )

    response = client.post("/api/v1/integrations/yandex/sync")

    assert response.status_code == status_code
    assert response.json()["error"]["message"] == message
