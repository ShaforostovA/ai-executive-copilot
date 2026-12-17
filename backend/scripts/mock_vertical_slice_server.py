from datetime import UTC, datetime
from uuid import uuid4

import uvicorn
from cryptography.fernet import Fernet
from pydantic import SecretStr

from copilot_api.core.config import Settings
from copilot_api.infrastructure.calendar.mock import MockCalendarProvider
from copilot_api.infrastructure.credentials import CredentialCipher
from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
from copilot_api.infrastructure.yandex_imap import MailboxBatch, MailboxMessage
from copilot_api.main import create_app
from copilot_api.routers import calendar, yandex
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import AttentionItem, SourceDetail
from copilot_api.services.calendar import CalendarService
from copilot_api.services.dependencies import get_analysis_provider, get_optional_analysis_provider
from copilot_api.services.yandex_mail import YandexMailService


class MockIMAPClient:
    data_origin = DataOrigin.DEMO

    def __init__(self) -> None:
        self.messages = [
            MailboxMessage(
                uid=uid,
                uid_validity="42",
                external_id=f"42:{uid}",
                subject=f"Mock invoice approval {uid}",
                content="Synthetic local E2E message; no real mailbox is connected.",
                timestamp=datetime(2026, 12, 9, 9, uid, tzinfo=UTC),
            )
            for uid in (1, 2)
        ]

    async def verify_credentials(
        self,
        username: str,
        password: str,
        folder: str,
    ) -> None:
        return None

    async def fetch_new(
        self,
        username: str,
        password: str,
        folder: str,
        uid_validity: str | None,
        last_uid: int,
        limit: int,
    ) -> MailboxBatch:
        return MailboxBatch(
            uid_validity="42",
            messages=[message for message in self.messages if message.uid > last_uid][:limit],
        )


class MockAnalysisProvider:
    synthetic_only = True

    async def analyze(self, source: SourceDetail) -> AttentionItem:
        return AttentionItem(
            item_id=uuid4(),
            tenant_id=source.tenant_id,
            owner_id=source.owner_id,
            source_id=source.source_id,
            score=88,
            summary=source.title,
            importance_reason="Mock deadline requires executive review.",
            next_step="Review the mock invoice and approve the next action.",
            source_timestamp=source.source_timestamp,
            data_origin=DataOrigin.DEMO,
        )


def create_mock_application():
    settings = Settings()
    if settings.environment == "production":
        raise RuntimeError("Mock vertical slice server is development-only.")
    if settings.credential_encryption_key is None:
        settings.credential_encryption_key = SecretStr(Fernet.generate_key().decode("ascii"))
    settings.semantic_enabled = True
    settings.semantic_use_mock_providers = True
    settings.assistant_enabled = True
    settings.assistant_use_mock_provider = True
    imap_client = MockIMAPClient()
    calendar_client = MockCalendarProvider()
    application = create_app(settings)
    application.dependency_overrides[get_analysis_provider] = lambda: MockAnalysisProvider()
    application.dependency_overrides[get_optional_analysis_provider] = lambda: (
        MockAnalysisProvider()
    )

    def mock_service(request, session) -> YandexMailService:
        return YandexMailService(
            session,
            PostgresDashboardRepository(
                session,
                getattr(request.app.state, "semantic_index_hooks", None),
            ),
            imap_client,
            CredentialCipher(settings.credential_encryption_key),
            settings.allowed_folder_set,
        )

    yandex._service = mock_service

    def mock_calendar_service(request, session) -> CalendarService:
        return CalendarService(
            session,
            calendar_client,
            CredentialCipher(settings.credential_encryption_key),
            settings,
            getattr(request.app.state, "semantic_index_hooks", None),
        )

    calendar._service = mock_calendar_service
    return application


app = create_mock_application()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
