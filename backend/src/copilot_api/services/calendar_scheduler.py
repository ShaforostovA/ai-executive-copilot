import asyncio
import logging
import time
from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.core.config import Settings
from copilot_api.infrastructure.calendar.models import CalendarError
from copilot_api.infrastructure.calendar.provider import CalendarProvider
from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient
from copilot_api.infrastructure.credentials import CredentialCipher, CredentialEncryptionError
from copilot_api.infrastructure.database.models import (
    CalendarCollection,
    Connection,
    IntegrationCredential,
    Organization,
    User,
)
from copilot_api.infrastructure.database.repository import (
    AIRequestLimitError,
    PostgresDashboardRepository,
)
from copilot_api.infrastructure.gigachat.errors import GigaChatError
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.calendar import CalendarSyncResponse
from copilot_api.services.calendar import CalendarIntegrationError, CalendarService
from copilot_api.services.interfaces import AnalysisProvider
from copilot_api.services.workflow import AnalysisWorkflowError, AnalysisWorkflowService

logger = logging.getLogger(__name__)

_CalendarFactory = Callable[[], CalendarProvider]
_AnalysisFactory = Callable[[], AnalysisProvider]
_OwnerKey = tuple[UUID, UUID]


class CalendarSyncScheduler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        calendar_client_factory: _CalendarFactory | None = None,
        analysis_provider_factory: _AnalysisFactory | None = None,
        credential_cipher: CredentialCipher | None = None,
        clock: Callable[[], float] = time.monotonic,
        semantic_hooks=None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.semantic_hooks = semantic_hooks
        self.calendar_client_factory = calendar_client_factory or (
            lambda: YandexCalDAVClient(
                str(settings.calendar_caldav_base_url),
                settings.calendar_timeout_seconds,
                settings.calendar_default_timezone,
            )
        )
        self.analysis_provider_factory = analysis_provider_factory
        self.credential_cipher = credential_cipher
        self.clock = clock
        self.semaphore = asyncio.Semaphore(settings.calendar_auto_sync_max_concurrent)
        self.running: set[_OwnerKey] = set()
        self.tasks: set[asyncio.Task[CalendarSyncResponse | None]] = set()
        self.failure_counts: dict[_OwnerKey, int] = {}
        self.retry_after: dict[_OwnerKey, float] = {}

    @property
    def active(self) -> bool:
        return self.settings.calendar_auto_sync_enabled and not self.settings.use_demo_repository

    async def run(self) -> None:
        if not self.active:
            return
        while True:
            await self.run_once()
            await asyncio.sleep(self.settings.calendar_auto_sync_interval_seconds)

    async def run_once(self) -> None:
        now = self.clock()
        candidates = await self._list_candidates()
        due = [
            principal
            for principal in candidates
            if self.retry_after.get(
                (principal.organization_id, principal.user_id),
                0.0,
            )
            <= now
        ]
        tasks = [asyncio.create_task(self.sync_principal(principal)) for principal in due]
        if not tasks:
            return
        self.tasks.update(tasks)
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.tasks.difference_update(tasks)
        for result in results:
            if isinstance(result, Exception):
                logger.error("Calendar automatic sync failed: %s", type(result).__name__)

    async def sync_principal(self, principal: Principal) -> CalendarSyncResponse | None:
        from fastapi import HTTPException

        from copilot_api.services.control import permit

        try:
            async with permit(
                self.session_factory, self.settings, principal.user_id, "calendar_auto"
            ) as permissions:
                return await self._sync_permitted(principal, permissions)
        except HTTPException:
            return None

    async def _sync_permitted(self, principal, permissions):
        key = (principal.organization_id, principal.user_id)
        if key in self.running:
            return None
        self.running.add(key)
        try:
            async with self.semaphore:
                async with self.session_factory() as session:
                    client = self.calendar_client_factory()
                    try:
                        service = CalendarService(
                            session,
                            client,
                            self.credential_cipher
                            or CredentialCipher(self.settings.credential_encryption_key),
                            self.settings,
                            self.semantic_hooks,
                        )
                        if (
                            self.analysis_provider_factory is None
                            or permissions is not None
                            and "calendar_ai" not in permissions
                        ):
                            result = await service.sync(principal)
                        else:
                            provider_factory = self.analysis_provider_factory
                            async with provider_factory() as provider:
                                workflow = AnalysisWorkflowService(
                                    PostgresDashboardRepository(session),
                                    provider,
                                    self.settings.gigachat_model,
                                    self.settings.gigachat_requests_per_minute,
                                    self.settings.gigachat_daily_request_limit,
                                )
                                result = await service.sync(principal, workflow)
                    finally:
                        close = getattr(client, "aclose", None)
                        if close is not None:
                            await close()
            self.failure_counts.pop(key, None)
            self.retry_after.pop(key, None)
            return result
        except asyncio.CancelledError:
            raise
        except (
            AIRequestLimitError,
            AnalysisWorkflowError,
            CalendarError,
            CalendarIntegrationError,
            CredentialEncryptionError,
            GigaChatError,
            OSError,
            SQLAlchemyError,
            TimeoutError,
        ):
            failures = self.failure_counts.get(key, 0) + 1
            self.failure_counts[key] = failures
            delay = min(
                self.settings.calendar_auto_sync_retry_max_seconds,
                self.settings.calendar_auto_sync_retry_base_seconds * (2 ** (failures - 1)),
            )
            self.retry_after[key] = self.clock() + delay
            return None
        finally:
            self.running.discard(key)

    async def _list_candidates(self) -> list[Principal]:
        async with self.session_factory() as session:
            query = (
                select(Organization, User)
                .join(User, User.organization_id == Organization.id)
                .join(Connection, Connection.owner_id == User.id)
                .join(
                    IntegrationCredential,
                    IntegrationCredential.connection_id == Connection.id,
                )
                .join(
                    CalendarCollection,
                    CalendarCollection.connection_id == Connection.id,
                )
                .where(
                    Connection.organization_id == Organization.id,
                    Connection.provider == "yandex_calendar",
                    Connection.provider_account_id.is_not(None),
                    CalendarCollection.selected.is_(True),
                )
                .distinct()
            )
            rows = (await session.execute(query)).all()
        return [
            Principal(
                user_id=user.id,
                organization_id=organization.id,
                organization_slug=organization.slug,
                email=user.email,
            )
            for organization, user in rows
        ]
