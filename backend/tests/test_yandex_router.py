from uuid import UUID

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
from copilot_api.schemas.common import DataOrigin, IntegrationState
from copilot_api.schemas.dashboard import IntegrationStatus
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

    async def verify(self, principal):
        raise self.error


class SuccessfulVerificationService:
    async def verify(self, principal):
        return IntegrationStatus(
            integration_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
            provider="yandex_email",
            status=IntegrationState.CONNECTED,
            last_sync_at=None,
            detail="Yandex Mail credentials verified; no successful sync yet.",
            data_origin=DataOrigin.LIVE,
            credentials_configured=True,
        )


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


def test_yandex_verify_succeeds_with_live_ai_disabled(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        yandex,
        "_service",
        lambda request, session: SuccessfulVerificationService(),
    )

    response = client.post("/api/v1/integrations/yandex/verify")

    assert response.status_code == 200
    integration = response.json()["integration"]
    assert integration["status"] == "CONNECTED"
    assert integration["credentials_configured"] is True
    assert "password" not in response.text
    assert "email" not in integration


@pytest.mark.parametrize(
    ("error", "status_code", "message"),
    [
        (
            YandexIMAPAuthenticationError("Synthetic verify auth"),
            502,
            "Mailbox authentication failed.",
        ),
        (
            YandexIMAPError("Synthetic verify network"),
            503,
            "Mailbox verification failed.",
        ),
        (
            YandexIntegrationError("Synthetic verify disconnected"),
            503,
            "Mailbox verification failed.",
        ),
    ],
)
def test_yandex_verify_maps_typed_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status_code: int,
    message: str,
) -> None:
    monkeypatch.setattr(
        yandex,
        "_service",
        lambda request, session: FailingYandexService(error),
    )

    response = client.post("/api/v1/integrations/yandex/verify")

    assert response.status_code == status_code
    assert response.json()["error"]["message"] == message


def test_yandex_verify_is_rate_limited_per_owner(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        yandex,
        "_service",
        lambda request, session: SuccessfulVerificationService(),
    )

    for _ in range(5):
        assert client.post("/api/v1/integrations/yandex/verify").status_code == 200

    response = client.post("/api/v1/integrations/yandex/verify")
    assert response.status_code == 429
    assert response.json()["error"]["message"] == "Too many credential verification attempts."


def test_yandex_scheduler_status_is_disabled_by_default(client: TestClient) -> None:
    response = client.get("/api/v1/integrations/yandex/scheduler")

    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "active": False,
        "interval_seconds": 300,
        "max_concurrent_syncs": 2,
    }


def test_yandex_scheduler_status_reports_active_only_with_ai(
    app: FastAPI,
    client: TestClient,
) -> None:
    app.state.settings.gigachat_enabled = True
    app.state.settings.yandex_auto_sync_enabled = True
    app.state.settings.use_demo_repository = False

    response = client.get("/api/v1/integrations/yandex/scheduler")

    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["active"] is True


def test_yandex_verify_unwraps_single_typed_error_group(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = ExceptionGroup(
        "Synthetic middleware group",
        [YandexIMAPError("Synthetic IMAP timeout")],
    )
    monkeypatch.setattr(
        yandex,
        "_service",
        lambda request, session: FailingYandexService(error),
    )

    response = client.post("/api/v1/integrations/yandex/verify")

    assert response.status_code == 503
    assert response.json()["error"]["message"] == "Mailbox verification failed."
