import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from copilot_api.core.config import Settings
from copilot_api.core.security import hash_password, hash_session_token
from copilot_api.infrastructure.calendar.mock import MockCalendarProvider
from copilot_api.infrastructure.calendar.models import CalendarNetworkError
from copilot_api.infrastructure.credentials import CredentialCipher
from copilot_api.infrastructure.database.engine import (
    create_database_engine,
    create_session_factory,
)
from copilot_api.infrastructure.database.models import (
    AIRequest,
    AnalysisResult,
    AuthSession,
    CalendarEventRecord,
    Connection,
    IntegrationCredential,
    Organization,
    SourceMessage,
    User,
)
from copilot_api.infrastructure.database.repository import (
    AIRequestLimitError,
    PostgresDashboardRepository,
)
from copilot_api.infrastructure.gigachat.errors import (
    GigaChatResponseError,
    LiveCompletionLimitError,
)
from copilot_api.infrastructure.gigachat.live_acceptance import LiveCompletionLimiter
from copilot_api.infrastructure.yandex_imap import (
    MailboxBatch,
    MailboxMessage,
    YandexIMAPAuthenticationError,
    YandexIMAPError,
)
from copilot_api.main import create_app
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.common import DataOrigin, IntegrationState
from copilot_api.schemas.dashboard import AttentionItem, SourceDetail
from copilot_api.schemas.workflow import SyntheticAnalysisRequest
from copilot_api.services.auth import AuthService
from copilot_api.services.calendar import CalendarIntegrationError, CalendarService
from copilot_api.services.calendar_read import read_calendar_events
from copilot_api.services.calendar_scheduler import CalendarSyncScheduler
from copilot_api.services.dependencies import get_analysis_provider
from copilot_api.services.maintenance import cleanup_expired_sessions
from copilot_api.services.workflow import AnalysisWorkflowService
from copilot_api.services.yandex_mail import YandexIntegrationError, YandexMailService
from copilot_api.services.yandex_scheduler import YandexSyncScheduler

_PASSWORD = "integration-test-password"
_BACKEND_DIRECTORY = Path(__file__).parents[2]


@pytest.fixture(scope="session")
def database_url() -> str:
    value = os.getenv("COPILOT_TEST_DATABASE_URL")
    if value is None:
        pytest.skip("COPILOT_TEST_DATABASE_URL is required for PostgreSQL tests.")
    return value


@pytest.fixture(scope="session", autouse=True)
def migrate_database(database_url: str) -> None:
    environment = {**os.environ, "COPILOT_DATABASE_URL": database_url}
    for arguments in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
            cwd=_BACKEND_DIRECTORY,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )


@pytest_asyncio.fixture
async def db_session(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url, connect_args={"timeout": 2})
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE auth_sessions, analysis_results, source_messages, "
                "connections, users, organizations CASCADE"
            )
        )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def create_user(
    session: AsyncSession,
    slug: str,
    email: str,
) -> tuple[Organization, User]:
    organization = Organization(
        id=uuid4(),
        slug=slug,
        name=f"Synthetic {slug}",
    )
    user = User(
        id=uuid4(),
        organization_id=organization.id,
        email=email,
        password_hash=hash_password(_PASSWORD),
        is_active=True,
    )
    session.add_all((organization, user))
    await session.commit()
    return organization, user


def synthetic_source(
    organization: Organization,
    owner: User,
    external_id: str,
) -> SourceDetail:
    return SourceDetail(
        source_id=uuid4(),
        tenant_id=organization.id,
        owner_id=owner.id,
        external_id=external_id,
        source_type="synthetic",
        title=f"Synthetic {external_id}",
        content="Synthetic integration test content",
        source_timestamp=datetime(2026, 11, 25, 12, 0, tzinfo=UTC),
        source_url=None,
        data_origin=DataOrigin.DEMO,
    )


async def add_analysis(
    session: AsyncSession,
    source: SourceDetail,
    score: int = 75,
) -> None:
    session.add(
        AnalysisResult(
            id=uuid4(),
            organization_id=source.tenant_id,
            owner_id=source.owner_id,
            source_message_id=source.source_id,
            score=score,
            summary="Synthetic analysis",
            importance_reason="Synthetic integration reason",
            next_step="Synthetic next step",
            model="integration-fixture",
            data_origin=DataOrigin.DEMO.value,
        )
    )
    await session.commit()


@pytest.mark.asyncio
async def test_source_ingestion_is_idempotent(db_session: AsyncSession) -> None:
    organization, owner = await create_user(
        db_session,
        "idempotency",
        "owner@example.test",
    )
    repository = PostgresDashboardRepository(db_session)
    source = synthetic_source(organization, owner, "event-001")
    first = await repository.record_source_message(source)
    second = await repository.record_source_message(source)
    count = (
        await db_session.execute(
            select(func.count())
            .select_from(SourceMessage)
            .where(
                SourceMessage.organization_id == organization.id,
                SourceMessage.owner_id == owner.id,
            )
        )
    ).scalar_one()
    assert first.source_id == second.source_id
    assert count == 1


@pytest.mark.asyncio
async def test_repository_enforces_owner_and_tenant_isolation(
    db_session: AsyncSession,
) -> None:
    organization_a, owner_a1 = await create_user(
        db_session,
        "tenant-a",
        "a1@example.test",
    )
    owner_a2 = User(
        id=uuid4(),
        organization_id=organization_a.id,
        email="a2@example.test",
        password_hash=hash_password(_PASSWORD),
        is_active=True,
    )
    db_session.add(owner_a2)
    await db_session.commit()
    organization_b, owner_b = await create_user(
        db_session,
        "tenant-b",
        "b1@example.test",
    )
    repository = PostgresDashboardRepository(db_session)
    sources = []
    for organization, owner, external_id in (
        (organization_a, owner_a1, "a1-event"),
        (organization_a, owner_a2, "a2-event"),
        (organization_b, owner_b, "b1-event"),
    ):
        source = await repository.record_source_message(
            synthetic_source(organization, owner, external_id)
        )
        await add_analysis(db_session, source)
        connection = Connection(
            id=uuid4(),
            organization_id=organization.id,
            owner_id=owner.id,
            provider="synthetic",
            status=IntegrationState.NOT_CONFIGURED.value,
            last_sync_at=None,
            detail="Synthetic integration test",
            data_origin=DataOrigin.DEMO.value,
        )
        db_session.add(connection)
        sources.append(source)
    await db_session.commit()

    digest_a1 = await repository.get_current_digest(organization_a.id, owner_a1.id)
    digest_a2 = await repository.get_current_digest(organization_a.id, owner_a2.id)
    digest_b = await repository.get_current_digest(organization_b.id, owner_b.id)
    assert [item.source_id for item in digest_a1.attention_items] == [sources[0].source_id]
    assert digest_a1.attention_items[0].source_type == "synthetic"
    assert digest_a1.attention_items[0].source_title == "Synthetic a1-event"
    assert [item.source_id for item in digest_a2.attention_items] == [sources[1].source_id]
    assert [item.source_id for item in digest_b.attention_items] == [sources[2].source_id]
    assert (
        await repository.get_source_by_id(
            sources[0].source_id,
            organization_a.id,
            owner_a2.id,
        )
        is None
    )
    assert (
        await repository.get_source_by_id(
            sources[0].source_id,
            organization_b.id,
            owner_b.id,
        )
        is None
    )
    integrations_a1 = await repository.list_integrations(
        organization_a.id,
        owner_a1.id,
    )
    assert len(integrations_a1) == 1
    assert integrations_a1[0].data_origin is DataOrigin.DEMO


@pytest.mark.asyncio
async def test_auth_sessions_store_hashes_and_logout(db_session: AsyncSession) -> None:
    organization, owner = await create_user(
        db_session,
        "auth",
        "auth@example.test",
    )
    service = AuthService(db_session, session_ttl_minutes=30)
    assert await service.login("auth", owner.email, "wrong-password") is None
    authenticated = await service.login("auth", owner.email, _PASSWORD)
    assert authenticated is not None
    stored = (
        await db_session.execute(select(AuthSession).where(AuthSession.user_id == owner.id))
    ).scalar_one()
    assert stored.token_hash == hash_session_token(authenticated.token)
    assert stored.token_hash != authenticated.token
    principal = await service.get_principal(authenticated.token)
    assert principal is not None
    assert principal.organization_id == organization.id
    await service.logout(authenticated.token)
    assert await service.get_principal(authenticated.token) is None


@pytest.mark.asyncio
async def test_expired_session_is_rejected(db_session: AsyncSession) -> None:
    _, owner = await create_user(db_session, "expiry", "expiry@example.test")
    service = AuthService(db_session, session_ttl_minutes=30)
    authenticated = await service.login("expiry", owner.email, _PASSWORD)
    assert authenticated is not None
    stored = (
        await db_session.execute(select(AuthSession).where(AuthSession.user_id == owner.id))
    ).scalar_one()
    stored.expires_at = datetime(2020, 1, 1, tzinfo=UTC)
    await db_session.commit()
    assert await service.get_principal(authenticated.token) is None


@pytest.mark.asyncio
async def test_http_auth_cookie_and_dashboard(db_session: AsyncSession) -> None:
    organization, owner = await create_user(
        db_session,
        "http-auth",
        "http@example.test",
    )
    repository = PostgresDashboardRepository(db_session)
    source = await repository.record_source_message(
        synthetic_source(organization, owner, "http-event")
    )
    await add_analysis(db_session, source)
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=os.environ["COPILOT_TEST_DATABASE_URL"],
        use_demo_repository=False,
        session_cookie_secure=False,
    )
    with TestClient(create_app(settings), headers={"Origin": "http://testserver"}) as client:
        assert client.get("/api/v1/dashboard").status_code == 401
        wrong_login = client.post(
            "/api/v1/auth/login",
            json={
                "organization_slug": "http-auth",
                "email": owner.email,
                "password": "wrong-password",
            },
        )
        assert wrong_login.status_code == 401
        login = client.post(
            "/api/v1/auth/login",
            json={
                "organization_slug": "http-auth",
                "email": owner.email,
                "password": _PASSWORD,
            },
        )
        assert login.status_code == 200
        assert "token" not in login.json()
        cookie = login.headers["Set-Cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Secure" not in cookie
        assert client.get("/api/v1/auth/me").status_code == 200
        dashboard = client.get("/api/v1/dashboard")
        assert dashboard.status_code == 200
        route = f"/api/v1/dashboard/sources/{source.source_id}"
        choices = {"hidden": True, "manual_score": 0}
        assert client.put(route, json={**choices, "manual_score": 101}).status_code == 422
        assert client.put(f"/api/v1/dashboard/sources/{uuid4()}", json=choices).status_code == 404
        assert client.put(route, json=choices).status_code == 204
        item = client.get("/api/v1/dashboard").json()["attention_items"][0]
        assert item["hidden"] and item["score"] == 0
        assert client.put(route, json={"hidden": False, "manual_score": None}).status_code == 204
        assert (
            client.get("/api/v1/dashboard").json()["attention_items"]
            == dashboard.json()["attention_items"]
        )
        services = client.get("/api/v1/system/services")
        assert services.status_code == 200
        assert services.json()[0]["mode"] == "disabled"
        assert set(services.json()[0]) == {"name", "mode", "last_success", "setup", "problem"}
        assert dashboard.json()["attention_items"][0]["source_id"] == str(source.source_id)
        assert client.get(f"/api/v1/sources/{source.source_id}").status_code == 200
        assert client.post("/api/v1/auth/logout").status_code == 204
        assert client.get("/api/v1/auth/me").status_code == 401


@pytest.mark.asyncio
async def test_readiness_checks_real_database(database_url: str) -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=database_url,
        use_demo_repository=False,
        session_cookie_secure=False,
    )
    with TestClient(create_app(settings), headers={"Origin": "http://testserver"}) as client:
        response = client.get("/readyz")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ready",
            "checks": {"application": "ok", "database": "ok", "semantic": "disabled"},
        }
        assert client.get("/healthz").status_code == 200

    unavailable = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql+asyncpg://127.0.0.1:1/copilot",
        database_connect_timeout_seconds=0.2,
        use_demo_repository=False,
        session_cookie_secure=False,
    )
    with TestClient(create_app(unavailable)) as client:
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["checks"]["database"] == "error"


class MockAnalysisProvider:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def analyze(self, source: SourceDetail) -> AttentionItem:
        self.calls += 1
        if self.fail:
            raise GigaChatResponseError("Synthetic provider failure")
        return AttentionItem(
            item_id=uuid4(),
            tenant_id=source.tenant_id,
            owner_id=source.owner_id,
            source_id=source.source_id,
            score=88,
            summary="Mock LIVE analysis",
            importance_reason="Synthetic workflow deadline",
            next_step="Review the synthetic workflow action",
            source_timestamp=source.source_timestamp,
            data_origin=DataOrigin.LIVE,
        )


def workflow_payload() -> SyntheticAnalysisRequest:
    return SyntheticAnalysisRequest(
        source_id=uuid4(),
        external_id="workflow-event-001",
        source_type="synthetic",
        title="Synthetic workflow message",
        content="Synthetic message for mock AnalysisProvider workflow",
        source_timestamp=datetime(2026, 11, 25, 12, 0, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_ai_workflow_is_idempotent_and_updates_dashboard(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "workflow",
        "workflow@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    repository = PostgresDashboardRepository(db_session)
    provider = MockAnalysisProvider()
    service = AnalysisWorkflowService(repository, provider, "mock-gigachat")
    payload = workflow_payload()
    first = await service.run(payload, principal)
    second = await service.run(payload, principal)
    assert first.analysis.data_origin is DataOrigin.DEMO
    assert first.idempotent_replay is False
    assert second.idempotent_replay is True
    assert second.analysis.item_id == first.analysis.item_id
    assert provider.calls == 1
    count = (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one()
    assert count == 1
    dashboard = await repository.get_current_digest(organization.id, owner.id)
    assert dashboard.attention_items[0].data_origin is DataOrigin.DEMO


@pytest.mark.asyncio
async def test_ai_workflow_provider_error_does_not_create_demo_result(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "workflow-error",
        "workflow-error@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    repository = PostgresDashboardRepository(db_session)
    service = AnalysisWorkflowService(
        repository,
        MockAnalysisProvider(fail=True),
        "mock-gigachat",
    )
    with pytest.raises(GigaChatResponseError):
        await service.run(workflow_payload(), principal)
    count = (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one()
    assert count == 0
    dashboard = await repository.get_current_digest(organization.id, owner.id)
    assert dashboard.attention_items == []


@pytest.mark.asyncio
async def test_http_ai_workflow_requires_session_and_uses_mock_provider(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    organization, owner = await create_user(
        db_session,
        "workflow-http",
        "workflow-http@example.test",
    )
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=database_url,
        use_demo_repository=False,
        session_cookie_secure=False,
    )
    application = create_app(settings)
    provider = MockAnalysisProvider()
    application.dependency_overrides[get_analysis_provider] = lambda: provider
    with TestClient(application, headers={"Origin": "http://testserver"}) as client:
        payload = workflow_payload().model_dump(mode="json")
        assert client.post("/api/v1/analysis/run", json=payload).status_code == 401
        login = client.post(
            "/api/v1/auth/login",
            json={
                "organization_slug": organization.slug,
                "email": owner.email,
                "password": _PASSWORD,
            },
        )
        assert login.status_code == 200
        first = client.post("/api/v1/analysis/run", json=payload)
        assert first.status_code == 200
        assert first.json()["analysis"]["data_origin"] == "DEMO"
        second = client.post("/api/v1/analysis/run", json=payload)
        assert second.status_code == 200
        assert second.json()["idempotent_replay"] is True
        assert second.json()["analysis"]["item_id"] == first.json()["analysis"]["item_id"]
        assert provider.calls == 1


class MockIMAPClient:
    def __init__(self) -> None:
        self.calls = 0

    async def fetch_new(
        self,
        username: str,
        password: str,
        folder: str,
        uid_validity: str | None,
        last_uid: int,
        limit: int,
    ) -> MailboxBatch:
        self.calls += 1
        if last_uid >= 2:
            return MailboxBatch(uid_validity="42", messages=[])
        return MailboxBatch(
            uid_validity="42",
            messages=[
                MailboxMessage(
                    uid=uid,
                    uid_validity="42",
                    external_id=f"42:{uid}",
                    subject=f"Synthetic Yandex message {uid}",
                    content="Synthetic mock IMAP content",
                    timestamp=datetime(2026, 11, 26, 10, uid, tzinfo=UTC),
                )
                for uid in range(1, 3)
            ],
        )


@pytest.mark.asyncio
async def test_ai_daily_budget_is_persistent(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "ai-budget",
        "ai-budget@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    provider = MockAnalysisProvider()
    service = AnalysisWorkflowService(
        PostgresDashboardRepository(db_session),
        provider,
        "mock-gigachat",
        per_minute_limit=10,
        daily_limit=1,
    )
    await service.run(workflow_payload(), principal)
    second_payload = workflow_payload().model_copy(
        update={"source_id": uuid4(), "external_id": "workflow-event-002"}
    )
    with pytest.raises(AIRequestLimitError):
        await service.run(second_payload, principal)
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_expired_sessions_are_cleaned_automatically(
    db_session: AsyncSession,
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    _, owner = await create_user(db_session, "cleanup", "cleanup@example.test")
    service = AuthService(db_session, session_ttl_minutes=30)
    authenticated = await service.login("cleanup", owner.email, _PASSWORD)
    assert authenticated is not None
    stored = (
        await db_session.execute(select(AuthSession).where(AuthSession.user_id == owner.id))
    ).scalar_one()
    stored.expires_at = datetime(2020, 1, 1, tzinfo=UTC)
    await db_session.commit()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    assert await cleanup_expired_sessions(factory) == 1
    count = (await db_session.execute(select(func.count()).select_from(AuthSession))).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_yandex_mock_imap_sync_ai_isolation_and_revoke(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "yandex",
        "yandex@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    repository = PostgresDashboardRepository(db_session)
    cipher = CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    client = MockIMAPClient()
    service = YandexMailService(
        db_session,
        repository,
        client,
        cipher,
        {"INBOX"},
    )
    with pytest.raises(YandexIntegrationError):
        await service.connect(principal, owner.email, "synthetic-app-password", "Sent")
    integration = await service.connect(
        principal,
        owner.email,
        "synthetic-app-password",
        "INBOX",
    )
    credential = (
        await db_session.execute(
            select(IntegrationCredential).where(
                IntegrationCredential.connection_id == integration.integration_id
            )
        )
    ).scalar_one()
    assert "synthetic-app-password" not in credential.ciphertext
    assert owner.email not in credential.ciphertext
    provider = MockAnalysisProvider()
    workflow = AnalysisWorkflowService(
        repository,
        provider,
        "mock-gigachat",
        per_minute_limit=10,
        daily_limit=20,
    )
    first = await service.sync(principal, workflow)
    second = await service.sync(principal, workflow)
    assert first.imported_messages == 2
    assert first.analyzed_messages == 2
    assert second.imported_messages == 0
    assert second.analyzed_messages == 0
    assert provider.calls == 2
    dashboard = await repository.get_current_digest(organization.id, owner.id)
    assert len(dashboard.attention_items) == 2
    assert all(item.data_origin is DataOrigin.LIVE for item in dashboard.attention_items)

    other_organization, other_owner = await create_user(
        db_session,
        "yandex-other",
        "yandex-other@example.test",
    )
    assert (
        await repository.get_source_by_id(
            dashboard.attention_items[0].source_id,
            other_organization.id,
            other_owner.id,
        )
        is None
    )
    await service.revoke(principal)
    credentials = (
        await db_session.execute(select(func.count()).select_from(IntegrationCredential))
    ).scalar_one()
    assert credentials == 0
    revoked = await repository.list_integrations(organization.id, owner.id)
    yandex = next(item for item in revoked if item.integration_id == integration.integration_id)
    assert yandex.status is IntegrationState.NOT_CONFIGURED


class StaticMailboxClient:
    def __init__(self, uids: list[int]) -> None:
        self.messages = [self._message(uid) for uid in uids]
        self.calls = 0

    async def fetch_new(
        self,
        username: str,
        password: str,
        folder: str,
        uid_validity: str | None,
        last_uid: int,
        limit: int,
    ) -> MailboxBatch:
        self.calls += 1
        return MailboxBatch(
            uid_validity="42",
            messages=[message for message in self.messages if message.uid > last_uid][:limit],
        )

    @staticmethod
    def _message(uid: int) -> MailboxMessage:
        return MailboxMessage(
            uid=uid,
            uid_validity="42",
            external_id=f"42:{uid}",
            subject=f"Synthetic reliable message {uid}",
            content="Synthetic reliability test content",
            timestamp=datetime(2026, 11, 26, 10, uid, tzinfo=UTC),
        )


class FailOnceOnSecondMessageProvider(MockAnalysisProvider):
    def __init__(self) -> None:
        super().__init__()
        self.failed = False

    async def analyze(self, source: SourceDetail) -> AttentionItem:
        if source.external_id == "42:2" and not self.failed:
            self.calls += 1
            self.failed = True
            raise GigaChatResponseError("Synthetic second-message outage")
        return await super().analyze(source)


class ConcurrentAnalysisProvider(MockAnalysisProvider):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def analyze(self, source: SourceDetail) -> AttentionItem:
        self.calls += 1
        if self.calls == 1:
            self.started.set()
            await self.release.wait()
        return AttentionItem(
            item_id=uuid4(),
            tenant_id=source.tenant_id,
            owner_id=source.owner_id,
            source_id=source.source_id,
            score=88,
            summary="Mock LIVE analysis",
            importance_reason="Synthetic concurrency deadline",
            next_step="Review the synthetic concurrency action",
            source_timestamp=source.source_timestamp,
            data_origin=DataOrigin.LIVE,
        )


def reliability_service(
    session: AsyncSession,
    client: StaticMailboxClient,
    provider: MockAnalysisProvider,
    cipher: CredentialCipher,
) -> YandexMailService:
    repository = PostgresDashboardRepository(session)
    return YandexMailService(
        session,
        repository,
        client,
        cipher,
        {"INBOX"},
    )


def reliability_workflow(
    session: AsyncSession,
    provider: MockAnalysisProvider,
    per_minute_limit: int = 10,
    daily_limit: int = 20,
) -> AnalysisWorkflowService:
    return AnalysisWorkflowService(
        PostgresDashboardRepository(session),
        provider,
        "mock-gigachat",
        per_minute_limit=per_minute_limit,
        daily_limit=daily_limit,
    )


@pytest.mark.asyncio
async def test_yandex_partial_failure_preserves_contiguous_cursor_and_retries_without_loss(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "yandex-retry",
        "yandex-retry@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    cipher = CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    client = StaticMailboxClient([1, 2, 3])
    provider = FailOnceOnSecondMessageProvider()
    service = reliability_service(db_session, client, provider, cipher)
    workflow = reliability_workflow(db_session, provider)
    await service.connect(principal, owner.email, "synthetic-app-password", "INBOX")

    with pytest.raises(GigaChatResponseError):
        await service.sync(principal, workflow)

    connection = await service._connection(principal)
    assert connection is not None
    assert connection.sync_cursor == "42:1"
    assert connection.status == IntegrationState.CONNECTED.value
    assert (
        await db_session.execute(select(func.count()).select_from(SourceMessage))
    ).scalar_one() == 2
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 1
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 2

    retried = await service.sync(principal, workflow)
    assert retried.imported_messages == 1
    assert retried.analyzed_messages == 2
    assert retried.last_uid == 3
    assert connection.sync_cursor == "42:3"
    assert provider.calls == 4
    assert (
        await db_session.execute(select(func.count()).select_from(SourceMessage))
    ).scalar_one() == 3
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 3
    sources = (await db_session.execute(select(SourceMessage))).scalars().all()
    assert all(source.source_url is None for source in sources)

    repeated = await service.sync(principal, workflow)
    assert repeated.imported_messages == 0
    assert repeated.analyzed_messages == 0
    assert provider.calls == 4
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 4


@pytest.mark.asyncio
async def test_yandex_sync_serializes_concurrent_requests_and_consumes_budget_once(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "yandex-concurrent",
        "yandex-concurrent@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    cipher = CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    client = StaticMailboxClient([1])
    provider = ConcurrentAnalysisProvider()
    setup_service = reliability_service(db_session, client, provider, cipher)
    await setup_service.connect(principal, owner.email, "synthetic-app-password", "INBOX")
    engine = create_async_engine(
        os.environ["COPILOT_TEST_DATABASE_URL"],
        pool_size=2,
        max_overflow=0,
        connect_args={"timeout": 2},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def run_sync(session: AsyncSession):
        service = reliability_service(session, client, provider, cipher)
        workflow = reliability_workflow(session, provider)
        return await service.sync(principal, workflow)

    try:
        async with session_factory() as first_session, session_factory() as second_session:
            first_task = asyncio.create_task(run_sync(first_session))
            await asyncio.wait_for(provider.started.wait(), timeout=2)
            second_task = asyncio.create_task(run_sync(second_session))
            try:
                await asyncio.sleep(0.1)
                calls_while_first_was_blocked = provider.calls
            finally:
                provider.release.set()
            first, second = await asyncio.wait_for(
                asyncio.gather(first_task, second_task),
                timeout=5,
            )
    finally:
        await engine.dispose()

    assert calls_while_first_was_blocked == 1
    assert provider.calls == 1
    assert first.imported_messages + second.imported_messages == 1
    assert first.analyzed_messages + second.analyzed_messages == 1
    assert first.last_uid == second.last_uid == 1
    assert (
        await db_session.execute(select(func.count()).select_from(SourceMessage))
    ).scalar_one() == 1
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 1
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 1


@pytest.mark.asyncio
async def test_yandex_sync_budget_failure_does_not_advance_cursor_or_call_provider_twice(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "yandex-budget",
        "yandex-budget@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    cipher = CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    client = StaticMailboxClient([1])
    provider = MockAnalysisProvider()
    service = reliability_service(db_session, client, provider, cipher)
    workflow = reliability_workflow(db_session, provider, per_minute_limit=1, daily_limit=1)
    await service.connect(principal, owner.email, "synthetic-app-password", "INBOX")

    first = await service.sync(principal, workflow)
    assert first.analyzed_messages == 1
    client.messages.append(client._message(2))

    with pytest.raises(AIRequestLimitError):
        await service.sync(principal, workflow)

    connection = await service._connection(principal)
    assert connection is not None
    assert connection.sync_cursor == "42:1"
    assert provider.calls == 1
    assert (
        await db_session.execute(select(func.count()).select_from(SourceMessage))
    ).scalar_one() == 2
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 1
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 1


class FailOnceAnalysisRepository(PostgresDashboardRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
        self.should_fail = True

    async def record_analysis_result(
        self,
        analysis: AttentionItem,
        model_name: str,
    ) -> AttentionItem:
        if self.should_fail:
            self.should_fail = False
            raise SQLAlchemyError("Synthetic post-provider write failure")
        return await super().record_analysis_result(analysis, model_name)


@pytest.mark.asyncio
async def test_yandex_sync_cancellation_releases_lock_for_retry(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "yandex-cancelled",
        "yandex-cancelled@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    cipher = CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    client = StaticMailboxClient([1])
    provider = ConcurrentAnalysisProvider()
    setup_service = reliability_service(db_session, client, provider, cipher)
    await setup_service.connect(principal, owner.email, "synthetic-app-password", "INBOX")
    engine = create_async_engine(
        os.environ["COPILOT_TEST_DATABASE_URL"],
        pool_size=2,
        max_overflow=0,
        connect_args={"timeout": 2},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def run_sync(session: AsyncSession):
        service = reliability_service(session, client, provider, cipher)
        workflow = reliability_workflow(session, provider)
        return await service.sync(principal, workflow)

    try:
        async with session_factory() as cancelled_session:
            cancelled_task = asyncio.create_task(run_sync(cancelled_session))
            await asyncio.wait_for(provider.started.wait(), timeout=2)
            cancelled_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled_task

        async with session_factory() as retry_session:
            retried = await asyncio.wait_for(run_sync(retry_session), timeout=5)
    finally:
        await engine.dispose()

    assert retried.imported_messages == 0
    assert retried.analyzed_messages == 1
    assert retried.last_uid == 1
    assert provider.calls == 2
    assert (
        await db_session.execute(select(func.count()).select_from(SourceMessage))
    ).scalar_one() == 1
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 1
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 2


@pytest.mark.asyncio
async def test_yandex_post_provider_save_failure_retries_safely_and_charges_actual_attempts(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session,
        "yandex-save-failure",
        "yandex-save-failure@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    cipher = CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    client = StaticMailboxClient([1])
    provider = MockAnalysisProvider()
    repository = FailOnceAnalysisRepository(db_session)
    service = YandexMailService(
        db_session,
        repository,
        client,
        cipher,
        {"INBOX"},
    )
    workflow = AnalysisWorkflowService(repository, provider, "mock-gigachat")
    await service.connect(principal, owner.email, "synthetic-app-password", "INBOX")

    with pytest.raises(SQLAlchemyError):
        await service.sync(principal, workflow)
    await db_session.rollback()

    connection = await service._connection(principal)
    assert connection is not None
    assert connection.sync_cursor is None
    assert provider.calls == 1
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 0
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 1

    retried = await service.sync(principal, workflow)
    assert retried.imported_messages == 0
    assert retried.analyzed_messages == 1
    assert retried.last_uid == 1
    assert connection.sync_cursor == "42:1"
    assert provider.calls == 2
    assert (
        await db_session.execute(select(func.count()).select_from(SourceMessage))
    ).scalar_one() == 1
    assert (
        await db_session.execute(select(func.count()).select_from(AnalysisResult))
    ).scalar_one() == 1
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 2


class LifecycleIMAPClient(StaticMailboxClient):
    def __init__(self, uids: list[int]) -> None:
        super().__init__(uids)
        self.verify_calls = 0
        self.verify_error = None
        self.fetch_error = None

    async def verify_credentials(
        self,
        username: str,
        password: str,
        folder: str,
    ) -> None:
        self.verify_calls += 1
        if self.verify_error is not None:
            raise self.verify_error

    async def fetch_new(
        self,
        username: str,
        password: str,
        folder: str,
        uid_validity: str | None,
        last_uid: int,
        limit: int,
    ) -> MailboxBatch:
        if self.fetch_error is not None:
            raise self.fetch_error
        return await super().fetch_new(
            username,
            password,
            folder,
            uid_validity,
            last_uid,
            limit,
        )


async def lifecycle_service(
    db_session: AsyncSession,
    slug: str,
    client: LifecycleIMAPClient,
    provider: MockAnalysisProvider,
    cipher: CredentialCipher | None = None,
) -> tuple[YandexMailService, Principal]:
    organization, owner = await create_user(
        db_session,
        slug,
        f"{slug}@example.test",
    )
    principal = Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )
    cipher = cipher or CredentialCipher(SecretStr(Fernet.generate_key().decode("ascii")))
    service = reliability_service(db_session, client, provider, cipher)
    await service.connect(principal, owner.email, "synthetic-app-password", "INBOX")
    return service, principal


@pytest.mark.asyncio
async def test_yandex_verify_is_independent_from_ai_and_preserves_last_success(
    db_session: AsyncSession,
) -> None:
    client = LifecycleIMAPClient([1])
    provider = MockAnalysisProvider()
    service, principal = await lifecycle_service(db_session, "yandex-verify", client, provider)
    connection = await service._connection(principal)
    assert connection is not None
    connected = await service.verify(principal)
    assert connected.status is IntegrationState.CONNECTED
    assert connected.credentials_configured is True
    assert connected.last_sync_at is None
    assert connected.detail == "Yandex Mail credentials verified; no successful sync yet."
    assert client.verify_calls == 1
    assert client.calls == 0
    assert provider.calls == 0
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 0

    credential = (
        await db_session.execute(
            select(IntegrationCredential).where(
                IntegrationCredential.connection_id == connection.id
            )
        )
    ).scalar_one()
    assert "synthetic-app-password" not in credential.ciphertext
    assert principal.email not in credential.ciphertext

    workflow = reliability_workflow(db_session, provider)
    await service.sync(principal, workflow)
    last_sync_at = connection.last_sync_at
    cursor = connection.sync_cursor
    assert last_sync_at is not None
    verified_again = await service.verify(principal)
    assert verified_again.last_sync_at == last_sync_at
    assert connection.sync_cursor == cursor
    assert (
        verified_again.detail == "Yandex Mail credentials verified; last successful sync preserved."
    )
    assert provider.calls == 1
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 1


@pytest.mark.asyncio
async def test_yandex_reconnect_revoke_and_replace_reset_lifecycle_and_credentials(
    db_session: AsyncSession,
) -> None:
    client = LifecycleIMAPClient([1])
    provider = MockAnalysisProvider()
    service, principal = await lifecycle_service(db_session, "yandex-reconnect", client, provider)
    connection = await service._connection(principal)
    assert connection is not None
    await service.sync(principal, reliability_workflow(db_session, provider))
    old_ciphertext = (
        (
            await db_session.execute(
                select(IntegrationCredential).where(
                    IntegrationCredential.connection_id == connection.id
                )
            )
        )
        .scalar_one()
        .ciphertext
    )

    replaced = await service.connect(
        principal,
        "replacement@example.test",
        "replacement-app-password",
        "INBOX",
    )
    assert replaced.status is IntegrationState.NOT_CONFIGURED
    assert replaced.credentials_configured is True
    assert replaced.last_sync_at is None
    assert replaced.detail == "Yandex Mail credentials saved; IMAP verification has not completed."
    assert connection.sync_cursor is None
    new_ciphertext = (
        (
            await db_session.execute(
                select(IntegrationCredential).where(
                    IntegrationCredential.connection_id == connection.id
                )
            )
        )
        .scalar_one()
        .ciphertext
    )
    assert new_ciphertext != old_ciphertext
    assert "replacement-app-password" not in new_ciphertext
    assert "replacement@example.test" not in new_ciphertext

    await service.revoke(principal)
    assert connection.provider_account_id is None
    integrations = await service.repository.list_integrations(
        principal.organization_id,
        principal.user_id,
    )
    assert integrations[0].status is IntegrationState.NOT_CONFIGURED
    assert integrations[0].credentials_configured is False
    assert integrations[0].last_sync_at is None
    assert integrations[0].detail == "Yandex Mail access revoked; credentials deleted."
    assert (
        await db_session.execute(select(func.count()).select_from(IntegrationCredential))
    ).scalar_one() == 0

    reconnected = await service.connect(
        principal,
        "reconnected@example.test",
        "reconnected-app-password",
        "INBOX",
    )
    assert reconnected.status is IntegrationState.NOT_CONFIGURED
    assert reconnected.credentials_configured is True
    assert reconnected.last_sync_at is None
    assert (
        reconnected.detail == "Yandex Mail credentials saved; IMAP verification has not completed."
    )
    assert reconnected.detail != integrations[0].detail


@pytest.mark.asyncio
async def test_yandex_auth_failure_sets_error_and_preserves_last_success(
    db_session: AsyncSession,
) -> None:
    client = LifecycleIMAPClient([1])
    provider = MockAnalysisProvider()
    service, principal = await lifecycle_service(db_session, "yandex-auth-state", client, provider)
    connection = await service._connection(principal)
    assert connection is not None
    await service.sync(principal, reliability_workflow(db_session, provider))
    last_sync_at = connection.last_sync_at
    cursor = connection.sync_cursor
    client.verify_error = YandexIMAPAuthenticationError("Synthetic auth failure")

    with pytest.raises(YandexIMAPAuthenticationError):
        await service.verify(principal)

    assert connection.status == IntegrationState.ERROR.value
    assert connection.last_sync_at == last_sync_at
    assert connection.sync_cursor == cursor
    assert connection.detail == "Mailbox authentication failed; reconnect with a new app password."
    assert "synthetic-app-password" not in connection.detail
    assert principal.email not in connection.detail
    integrations = await service.repository.list_integrations(
        principal.organization_id,
        principal.user_id,
    )
    assert integrations[0].status is IntegrationState.ERROR
    assert integrations[0].credentials_configured is True
    assert integrations[0].last_sync_at == last_sync_at


@pytest.mark.asyncio
async def test_yandex_network_failure_sets_degraded_but_ai_failure_keeps_mailbox_connected(
    db_session: AsyncSession,
) -> None:
    client = LifecycleIMAPClient([1])
    provider = MockAnalysisProvider()
    service, principal = await lifecycle_service(db_session, "yandex-error-state", client, provider)
    connection = await service._connection(principal)
    assert connection is not None
    workflow = reliability_workflow(db_session, provider)
    await service.sync(principal, workflow)
    last_sync_at = connection.last_sync_at
    cursor = connection.sync_cursor
    client.fetch_error = YandexIMAPError("Synthetic network failure")

    with pytest.raises(YandexIMAPError):
        await service.sync(principal, workflow)

    assert connection.status == IntegrationState.DEGRADED.value
    assert connection.last_sync_at == last_sync_at
    assert connection.sync_cursor == cursor
    assert connection.detail == "Mailbox temporarily unavailable; retry synchronization later."

    client.fetch_error = None
    client.messages.append(client._message(2))
    provider.fail = True
    with pytest.raises(GigaChatResponseError):
        await service.sync(principal, workflow)

    assert connection.status == IntegrationState.CONNECTED.value
    assert connection.last_sync_at == last_sync_at
    assert connection.sync_cursor == cursor
    assert connection.detail == "Yandex Mail credentials verified; last successful sync preserved."
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 2


class BlockingVerificationIMAPClient(LifecycleIMAPClient):
    def __init__(self) -> None:
        super().__init__([])
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def verify_credentials(
        self,
        username: str,
        password: str,
        folder: str,
    ) -> None:
        self.verify_calls += 1
        self.started.set()
        await self.release.wait()


@pytest.mark.asyncio
async def test_yandex_verify_and_revoke_are_serialized(
    db_session: AsyncSession,
) -> None:
    client = BlockingVerificationIMAPClient()
    provider = MockAnalysisProvider()
    service, principal = await lifecycle_service(db_session, "yandex-verify-race", client, provider)
    engine = create_async_engine(
        os.environ["COPILOT_TEST_DATABASE_URL"],
        pool_size=2,
        max_overflow=0,
        connect_args={"timeout": 2},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    cipher = service.cipher

    try:
        async with session_factory() as verify_session, session_factory() as revoke_session:
            verify_service = reliability_service(verify_session, client, provider, cipher)
            revoke_service = reliability_service(revoke_session, client, provider, cipher)
            verify_task = asyncio.create_task(verify_service.verify(principal))
            await asyncio.wait_for(client.started.wait(), timeout=2)
            revoke_task = asyncio.create_task(revoke_service.revoke(principal))
            try:
                await asyncio.sleep(0.1)
                revoke_finished_before_release = revoke_task.done()
            finally:
                client.release.set()
            await asyncio.wait_for(asyncio.gather(verify_task, revoke_task), timeout=5)
    finally:
        await engine.dispose()

    assert revoke_finished_before_release is False
    connection = await service._connection(principal)
    assert connection is not None
    assert connection.status == IntegrationState.NOT_CONFIGURED.value
    assert connection.provider_account_id is None
    assert (
        await db_session.execute(select(func.count()).select_from(IntegrationCredential))
    ).scalar_one() == 0
    integrations = await service.repository.list_integrations(
        principal.organization_id,
        principal.user_id,
    )
    assert integrations[0].credentials_configured is False


class ProviderContext:
    def __init__(self, provider: MockAnalysisProvider) -> None:
        self.provider = provider

    async def __aenter__(self) -> MockAnalysisProvider:
        return self.provider

    async def __aexit__(self, *exc_info: object) -> None:
        return None


def automatic_sync_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=os.environ["COPILOT_TEST_DATABASE_URL"],
        use_demo_repository=False,
        session_cookie_secure=False,
        gigachat_enabled=True,
        credential_encryption_key=SecretStr(Fernet.generate_key().decode("ascii")),
        yandex_auto_sync_enabled=True,
        yandex_auto_sync_retry_base_seconds=0.1,
        yandex_auto_sync_retry_max_seconds=0.2,
    )


def automatic_scheduler(
    settings: Settings,
    client: StaticMailboxClient,
    provider: MockAnalysisProvider,
    cipher: CredentialCipher | None = None,
    clock=None,
) -> YandexSyncScheduler:
    engine = create_database_engine(settings)
    return YandexSyncScheduler(
        create_session_factory(engine),
        settings,
        provider_factory=lambda: ProviderContext(provider),
        imap_client_factory=lambda: client,
        credential_cipher=cipher,
        **({} if clock is None else {"clock": clock}),
    )


@pytest.mark.asyncio
async def test_yandex_auto_sync_is_idempotent_and_skips_revoked(
    db_session: AsyncSession,
) -> None:
    client = StaticMailboxClient([1])
    provider = MockAnalysisProvider()
    settings = automatic_sync_settings()
    cipher = CredentialCipher(settings.credential_encryption_key)
    service, principal = await lifecycle_service(
        db_session, "auto-idempotent", client, provider, cipher
    )
    scheduler = automatic_scheduler(settings, client, provider, cipher)
    try:
        await scheduler.run_once()
        await scheduler.run_once()
        assert provider.calls == 1
        assert (
            await db_session.execute(select(func.count()).select_from(AnalysisResult))
        ).scalar_one() == 1
        assert (
            await db_session.execute(select(func.count()).select_from(AIRequest))
        ).scalar_one() == 1

        await service.revoke(principal)
        await scheduler.run_once()
        assert provider.calls == 1
    finally:
        await scheduler.session_factory.kw["bind"].dispose()


@pytest.mark.asyncio
async def test_yandex_auto_sync_backs_off_after_provider_failure(
    db_session: AsyncSession,
) -> None:
    client = StaticMailboxClient([1])
    provider = MockAnalysisProvider()
    settings = automatic_sync_settings()
    cipher = CredentialCipher(settings.credential_encryption_key)
    _, principal = await lifecycle_service(db_session, "auto-backoff", client, provider, cipher)
    clock_value = 0.0
    scheduler = automatic_scheduler(settings, client, provider, cipher, clock=lambda: clock_value)
    provider.fail = True
    try:
        await scheduler.run_once()
        key = (principal.organization_id, principal.user_id)
        assert provider.calls == 1
        assert scheduler.retry_after[key] > clock_value

        provider.fail = False
        await scheduler.run_once()
        assert provider.calls == 1

        clock_value = 0.2
        await scheduler.run_once()
        assert provider.calls == 2
        assert key not in scheduler.retry_after
        assert (
            await db_session.execute(select(func.count()).select_from(AIRequest))
        ).scalar_one() == 2
    finally:
        await scheduler.session_factory.kw["bind"].dispose()


@pytest.mark.asyncio
async def test_yandex_auto_sync_multiple_instances_share_advisory_lock(
    db_session: AsyncSession,
) -> None:
    client = StaticMailboxClient([1])
    provider = ConcurrentAnalysisProvider()
    settings = automatic_sync_settings()
    cipher = CredentialCipher(settings.credential_encryption_key)
    _, principal = await lifecycle_service(
        db_session, "auto-multi-instance", client, provider, cipher
    )
    first_scheduler = automatic_scheduler(settings, client, provider, cipher)
    second_scheduler = automatic_scheduler(settings, client, provider, cipher)
    try:
        first_task = asyncio.create_task(first_scheduler.sync_principal(principal))
        await asyncio.wait_for(provider.started.wait(), timeout=2)
        second_task = asyncio.create_task(second_scheduler.sync_principal(principal))
        try:
            await asyncio.sleep(0.1)
            calls_while_blocked = provider.calls
        finally:
            provider.release.set()
        await asyncio.wait_for(asyncio.gather(first_task, second_task), timeout=5)
        assert calls_while_blocked == 1
        assert provider.calls == 1
        assert (
            await db_session.execute(select(func.count()).select_from(AnalysisResult))
        ).scalar_one() == 1
        assert (
            await db_session.execute(select(func.count()).select_from(AIRequest))
        ).scalar_one() == 1
    finally:
        await first_scheduler.session_factory.kw["bind"].dispose()
        await second_scheduler.session_factory.kw["bind"].dispose()


class LimitedConcurrencyProvider(MockAnalysisProvider):
    def __init__(self) -> None:
        super().__init__()
        self.active = 0
        self.max_active = 0
        self.at_limit = asyncio.Event()
        self.gate = asyncio.Event()

    async def analyze(self, source: SourceDetail) -> AttentionItem:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        if self.active == 2:
            self.at_limit.set()
        try:
            await self.gate.wait()
            return await super().analyze(source)
        finally:
            self.active -= 1


@pytest.mark.asyncio
async def test_yandex_auto_sync_limits_concurrent_batches(
    db_session: AsyncSession,
) -> None:
    client = StaticMailboxClient([1])
    provider = LimitedConcurrencyProvider()
    settings = automatic_sync_settings()
    cipher = CredentialCipher(settings.credential_encryption_key)
    _, first = await lifecycle_service(db_session, "auto-limit-1", client, provider, cipher)
    _, second = await lifecycle_service(db_session, "auto-limit-2", client, provider, cipher)
    _, third = await lifecycle_service(db_session, "auto-limit-3", client, provider, cipher)
    scheduler = automatic_scheduler(settings, client, provider, cipher)
    try:
        task = asyncio.create_task(scheduler.run_once())
        # Wait for actual overlap, independent of PostgreSQL connection startup time.
        try:
            await asyncio.wait_for(provider.at_limit.wait(), timeout=5)
            assert provider.max_active == 2
        finally:
            provider.gate.set()
            await asyncio.wait_for(task, timeout=5)
        assert provider.max_active == 2
        assert provider.calls == 3
        assert (
            await db_session.execute(select(func.count()).select_from(AIRequest))
        ).scalar_one() == 3
    finally:
        await scheduler.session_factory.kw["bind"].dispose()


@pytest.mark.asyncio
async def test_yandex_auto_sync_cancellation_allows_retry(
    db_session: AsyncSession,
) -> None:
    client = StaticMailboxClient([1])
    provider = ConcurrentAnalysisProvider()
    settings = automatic_sync_settings()
    cipher = CredentialCipher(settings.credential_encryption_key)
    _, principal = await lifecycle_service(db_session, "auto-cancel", client, provider, cipher)
    cancelled_scheduler = automatic_scheduler(settings, client, provider, cipher)
    retry_scheduler = automatic_scheduler(settings, client, provider, cipher)
    try:
        cancelled_task = asyncio.create_task(cancelled_scheduler.sync_principal(principal))
        await asyncio.wait_for(provider.started.wait(), timeout=2)
        cancelled_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled_task

        result = await asyncio.wait_for(
            retry_scheduler.sync_principal(principal),
            timeout=5,
        )
        assert result is not None
        assert result.last_uid == 1
        assert provider.calls == 2
        assert (
            await db_session.execute(select(func.count()).select_from(AIRequest))
        ).scalar_one() == 2
    finally:
        await cancelled_scheduler.session_factory.kw["bind"].dispose()
        await retry_scheduler.session_factory.kw["bind"].dispose()


@pytest.mark.asyncio
async def test_live_completion_limit_survives_ai_request_ledger_clear(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    organization, owner = await create_user(
        db_session,
        "live-limit-db-clear",
        "live-limit-db-clear@example.test",
    )
    db_session.add(AIRequest(organization_id=organization.id, owner_id=owner.id))
    await db_session.commit()
    counter_path = tmp_path / "counter.json"
    LiveCompletionLimiter(counter_path, 1).consume()

    await db_session.execute(text("TRUNCATE TABLE ai_requests"))
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 0

    with pytest.raises(LiveCompletionLimitError):
        LiveCompletionLimiter(counter_path, 1).consume()


def calendar_principal(organization: Organization, owner: User) -> Principal:
    return Principal(
        user_id=owner.id,
        organization_id=organization.id,
        organization_slug=organization.slug,
        email=owner.email,
    )


def calendar_service(
    session: AsyncSession,
    provider: MockCalendarProvider,
    encryption_key: str,
    semantic_hooks=None,
) -> CalendarService:
    settings = Settings(
        _env_file=None,
        environment="test",
        credential_encryption_key=SecretStr(encryption_key),
    )
    return CalendarService(
        session,
        provider,
        CredentialCipher(SecretStr(encryption_key)),
        settings,
        semantic_hooks,
    )


@pytest.mark.asyncio
async def test_calendar_lifecycle_updates_deletions_and_credentials(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session, "calendar-life", "calendar-life@example.test"
    )
    principal = calendar_principal(organization, owner)
    provider = MockCalendarProvider()
    key = Fernet.generate_key().decode("ascii")
    from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks

    service = calendar_service(db_session, provider, key, SemanticIndexHooks())
    app_password = "synthetic-calendar-app-password"

    integration = await service.connect(principal, owner.email, app_password)
    assert integration.status is IntegrationState.NOT_CONFIGURED
    assert integration.credentials_configured is True
    credential = (await db_session.execute(select(IntegrationCredential))).scalar_one()
    assert app_password not in credential.ciphertext
    assert owner.email not in credential.ciphertext

    integration = await service.verify(principal)
    assert integration.status is IntegrationState.CONNECTED
    calendars = await service.list_calendars(principal)
    assert len(calendars) == 2
    await service.select_calendars(principal, ["mock-work"])
    result = await service.sync(principal)
    assert result.imported_events == 2
    assert result.analyzed_events == 0
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM semantic_index_jobs WHERE operation = 'UPSERT'")
        )
    ) == 2
    assert (
        await db_session.execute(select(func.count()).select_from(CalendarEventRecord))
    ).scalar_one() == 2
    sources = (
        (
            await db_session.execute(
                select(SourceMessage).where(SourceMessage.source_type == "yandex_calendar")
            )
        )
        .scalars()
        .all()
    )
    assert {source.data_origin for source in sources} == {DataOrigin.DEMO.value}
    assert provider.list_calls == 1

    repeated = await service.sync(principal)
    assert repeated.imported_events == 0
    assert repeated.updated_events == 0
    assert repeated.deleted_events == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM semantic_index_jobs"))) == 2

    changed = provider.events[0]
    changed.summary = "DEMO: Updated strategy"
    changed.etag = "strategy-v2"
    changed.sequence = 2
    changed_result = await service.sync(principal)
    assert changed_result.updated_events == 1
    assert (
        await db_session.scalar(
            text("SELECT max(generation) FROM semantic_index_jobs WHERE operation = 'UPSERT'")
        )
    ) == 2
    updated_source = await db_session.get(
        SourceMessage,
        uuid5(
            UUID("66666666-6666-4666-8666-666666666666"),
            f"{organization.id}:{owner.id}:mock-work:{changed.occurrence_id}",
        ),
    )
    assert updated_source.title == "DEMO: Updated strategy"

    provider.deleted_hrefs.add(changed.resource_href)
    deleted_result = await service.sync(principal)
    assert deleted_result.deleted_events == 1
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM semantic_index_jobs WHERE operation = 'DELETE'")
        )
    ) == 1
    assert (
        await db_session.execute(select(func.count()).select_from(CalendarEventRecord))
    ).scalar_one() == 1

    await service.revoke(principal)
    assert (
        await db_session.execute(select(func.count()).select_from(IntegrationCredential))
    ).scalar_one() == 0
    assert all(not item.selected for item in await service.list_calendars(principal))
    history = await service.events(
        principal,
        datetime.now(UTC) - timedelta(days=1),
        datetime.now(UTC) + timedelta(days=60),
    )
    assert history.events
    selected_history = await read_calendar_events(
        db_session,
        principal,
        datetime.now(UTC) - timedelta(days=1),
        datetime.now(UTC) + timedelta(days=60),
        selected_only=True,
    )
    assert selected_history.events == []
    with pytest.raises(CalendarIntegrationError):
        await service.sync(principal)


@pytest.mark.asyncio
async def test_calendar_tenant_isolation(db_session: AsyncSession) -> None:
    organization_a, owner_a = await create_user(db_session, "calendar-a", "calendar-a@example.test")
    organization_b, owner_b = await create_user(db_session, "calendar-b", "calendar-b@example.test")
    key = Fernet.generate_key().decode("ascii")
    provider = MockCalendarProvider()
    service_a = calendar_service(db_session, provider, key)
    await service_a.connect(
        calendar_principal(organization_a, owner_a), owner_a.email, "synthetic-calendar-password"
    )
    await service_a.verify(calendar_principal(organization_a, owner_a))

    service_b = calendar_service(db_session, provider, key)
    principal_b = calendar_principal(organization_b, owner_b)
    assert await service_b.list_calendars(principal_b) == []
    with pytest.raises(CalendarIntegrationError):
        await service_b.select_calendars(principal_b, ["mock-work"])
    with pytest.raises(CalendarIntegrationError):
        await service_b.sync(principal_b)
    start = datetime.now(UTC) - timedelta(days=1)
    end = datetime.now(UTC) + timedelta(days=60)
    assert (await service_b.events(principal_b, start, end)).events == []


@pytest.mark.asyncio
async def test_calendar_concurrent_sync_is_serialized(db_session: AsyncSession) -> None:
    organization, owner = await create_user(
        db_session, "calendar-race", "calendar-race@example.test"
    )
    principal = calendar_principal(organization, owner)
    key = Fernet.generate_key().decode("ascii")

    class SlowMockCalendarProvider(MockCalendarProvider):
        async def fetch_new(self, *args, **kwargs):
            raise AssertionError("Unused")

        async def fetch_events(self, *args, **kwargs):
            await asyncio.sleep(0.05)
            return await super().fetch_events(*args, **kwargs)

    provider = SlowMockCalendarProvider()
    service = calendar_service(db_session, provider, key)
    await service.connect(principal, owner.email, "synthetic-calendar-password")
    await service.verify(principal)
    await service.select_calendars(principal, ["mock-work"])
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    async with factory() as first_session, factory() as second_session:
        first = calendar_service(first_session, provider, key)
        second = calendar_service(second_session, provider, key)
        results = await asyncio.gather(first.sync(principal), second.sync(principal))

    assert sorted(result.imported_events for result in results) == [0, 2]
    assert (
        await db_session.execute(select(func.count()).select_from(CalendarEventRecord))
    ).scalar_one() == 2


class FailingMockCalendarProvider(MockCalendarProvider):
    async def fetch_events(self, *args, **kwargs):
        raise CalendarNetworkError("Synthetic calendar outage")


@pytest.mark.asyncio
async def test_calendar_scheduler_success_backoff_and_revoked_skip(
    db_session: AsyncSession,
) -> None:
    organization, owner = await create_user(
        db_session, "calendar-scheduler", "calendar-scheduler@example.test"
    )
    principal = calendar_principal(organization, owner)
    key = Fernet.generate_key().decode("ascii")
    provider = MockCalendarProvider()
    service = calendar_service(db_session, provider, key)
    await service.connect(principal, owner.email, "synthetic-calendar-password")
    await service.verify(principal)
    await service.select_calendars(principal, ["mock-work"])
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        environment="test",
        calendar_auto_sync_enabled=True,
        credential_encryption_key=SecretStr(key),
    )
    scheduler = CalendarSyncScheduler(
        factory,
        settings,
        calendar_client_factory=lambda: provider,
        credential_cipher=CredentialCipher(SecretStr(key)),
        clock=lambda: 1000.0,
    )

    assert scheduler.active is True
    await scheduler.run_once()
    assert scheduler.running == set()
    assert (
        await db_session.execute(select(func.count()).select_from(CalendarEventRecord))
    ).scalar_one() == 2

    failing_provider = FailingMockCalendarProvider()
    failing_scheduler = CalendarSyncScheduler(
        factory,
        settings,
        calendar_client_factory=lambda: failing_provider,
        credential_cipher=CredentialCipher(SecretStr(key)),
        clock=lambda: 1000.0,
    )
    await failing_scheduler.run_once()
    assert failing_scheduler.retry_after[(organization.id, owner.id)] == 1030.0
    await failing_scheduler.run_once()
    assert failing_scheduler.failure_counts[(organization.id, owner.id)] == 1

    await service.revoke(principal)
    assert await scheduler._list_candidates() == []


@pytest.mark.asyncio
async def test_calendar_ai_budget_and_shared_dashboard(db_session: AsyncSession) -> None:
    organization, owner = await create_user(db_session, "calendar-ai", "calendar-ai@example.test")
    principal = calendar_principal(organization, owner)
    key = Fernet.generate_key().decode("ascii")
    calendar_provider = MockCalendarProvider()
    analysis_provider = MockAnalysisProvider()
    service = calendar_service(db_session, calendar_provider, key)
    await service.connect(principal, owner.email, "synthetic-calendar-password")
    await service.verify(principal)
    await service.select_calendars(principal, ["mock-work"])
    repository = PostgresDashboardRepository(db_session)
    workflow = AnalysisWorkflowService(
        repository,
        analysis_provider,
        "mock-gigachat",
        per_minute_limit=10,
        daily_limit=10,
    )

    result = await service.sync(principal, workflow)
    assert result.imported_events == 2
    assert result.analyzed_events == 2
    assert analysis_provider.calls == 2
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 2
    events = await service.events(
        principal,
        datetime.now(UTC) - timedelta(days=1),
        datetime.now(UTC) + timedelta(days=60),
    )
    assert len(events.events) == 2
    assert {event.score for event in events.events} == {88}
    assert "конфликтов: 1" in events.schedule_summary
    digest = await repository.get_current_digest(organization.id, owner.id)
    assert {item.source_type for item in digest.attention_items} == {"yandex_calendar"}

    repeated = await service.sync(principal, workflow)
    assert repeated.analyzed_events == 0
    assert analysis_provider.calls == 2
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 2

    calendar_provider.events[0].summary = "DEMO: Changed strategy"
    calendar_provider.events[0].etag = "strategy-v3"
    changed = await service.sync(principal, workflow)
    assert changed.updated_events == 1
    assert changed.analyzed_events == 1
    assert analysis_provider.calls == 3
    assert (await db_session.execute(select(func.count()).select_from(AIRequest))).scalar_one() == 3


@pytest.mark.asyncio
async def test_planner_confirm_requires_exact_active_version(db_session, monkeypatch):
    from datetime import UTC, datetime, timedelta

    import httpx

    from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient
    from copilot_api.routers import calendar

    org, user = await create_user(db_session, "planner", "planner@example.test")
    principal = calendar_principal(org, user)
    key = Fernet.generate_key().decode("ascii")
    service = calendar_service(db_session, MockCalendarProvider(), key)
    await service.connect(principal, user.email, "synthetic-only")
    await service.verify(principal)
    await service.select_calendars(principal, ["mock-work"])
    await service.sync(principal)
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=os.environ["COPILOT_TEST_DATABASE_URL"],
        credential_encryption_key=SecretStr(key),
        session_cookie_secure=False,
    )
    writes = []
    stored = None

    def handler(request):
        nonlocal stored
        if request.method == "PROPFIND":
            return httpx.Response(
                207,
                text='<multistatus xmlns="DAV:"><current-user-privilege-set><privilege><bind/></privilege></current-user-privilege-set></multistatus>',
            )
        if request.method == "REPORT":
            return httpx.Response(207, text='<multistatus xmlns="DAV:"/>')
        if request.method == "GET":
            return httpx.Response(200, content=stored) if stored else httpx.Response(404)
        assert request.method == "PUT"
        stored = request.content
        writes.append(request.url)
        return httpx.Response(201)

    def mocked_service(request, session):
        provider = YandexCalDAVClient(
            base_url="https://caldav.mock",
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        return CalendarService(session, provider, CredentialCipher(SecretStr(key)), settings)

    monkeypatch.setattr(calendar, "_service", mocked_service)
    url = "/api/v1/calendar/planner/"
    first = (datetime.now(UTC) + timedelta(days=5)).date()
    body = {
        "first": str(first),
        "last": str(first + timedelta(days=5)),
        "zone": "Europe/Moscow",
        "title": "Контроль",
        "duration": 30,
    }
    with TestClient(create_app(settings), headers={"Origin": "http://testserver"}) as client:
        assert client.post(url + "options", json=body).status_code == 401
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"organization_slug": "planner", "email": user.email, "password": _PASSWORD},
            ).status_code
            == 200
        )
        options = client.post(url + "options", json=body).json()
        assert options["write"] is False
        choice = {**body, "start": options["options"][0], "calendar_id": "mock-work"}
        version = client.post(url + "preview", json=choice).json()["version"]
        confirmation = {"confirmed": True, "version": version}
        assert client.post(url + "confirm", json=confirmation).status_code == 403
        settings.calendar_write_enabled = True
        assert (
            client.post(url + "confirm", json={**confirmation, "title": "tampered"}).status_code
            == 422
        )
        assert (
            client.post(url + "confirm", json={"confirmed": True, "version": "forged"}).status_code
            == 409
        )
        assert not writes
        response = client.post(url + "confirm", json=confirmation)
        assert response.status_code == 200 and response.json()["invitations_sent"] is False
        assert client.post(url + "confirm", json=confirmation).json() == response.json()
        assert len(writes) == 1
        await service.select_calendars(principal, [])
        assert client.post(url + "confirm", json=confirmation).status_code == 409
        assert len(writes) == 1
