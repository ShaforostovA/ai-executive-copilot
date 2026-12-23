import asyncio
import logging
import time
from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.core.config import Settings
from copilot_api.infrastructure.credentials import CredentialCipher, CredentialEncryptionError
from copilot_api.infrastructure.database.models import (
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
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.infrastructure.yandex_imap import (
    IMAPClient,
    YandexIMAPClient,
    YandexIMAPError,
)
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.yandex import YandexSyncResponse
from copilot_api.services.interfaces import AnalysisProvider
from copilot_api.services.workflow import AnalysisWorkflowError, AnalysisWorkflowService
from copilot_api.services.yandex_mail import YandexIntegrationError, YandexMailService

logger = logging.getLogger(__name__)

_ProviderFactory = Callable[[], AnalysisProvider]
_IMAPFactory = Callable[[], IMAPClient]
_OwnerKey = tuple[UUID, UUID]


class YandexSyncScheduler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        provider_factory: _ProviderFactory | None = None,
        imap_client_factory: _IMAPFactory | None = None,
        credential_cipher: CredentialCipher | None = None,
        clock: Callable[[], float] = time.monotonic,
        semantic_hooks=None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.semantic_hooks = semantic_hooks
        self.credential_cipher = credential_cipher
        self.provider_factory = provider_factory or (lambda: GigaChatProvider(settings))
        self.imap_client_factory = imap_client_factory or (
            lambda: YandexIMAPClient(settings.yandex_imap_host, settings.yandex_imap_port)
        )
        self.clock = clock
        self.semaphore = asyncio.Semaphore(settings.yandex_auto_sync_max_concurrent)
        self.running: set[_OwnerKey] = set()
        self.tasks: set[asyncio.Task[YandexSyncResponse | None]] = set()
        self.failure_counts: dict[_OwnerKey, int] = {}
        self.retry_after: dict[_OwnerKey, float] = {}

    @property
    def active(self) -> bool:
        return (
            self.settings.yandex_auto_sync_enabled
            and (self.settings.gigachat_enabled or self.settings.deployment_profile != "legacy")
            and not self.settings.use_demo_repository
        )

    async def run(self) -> None:
        if not self.active:
            return
        while True:
            await self.run_once()
            await asyncio.sleep(self.settings.yandex_auto_sync_interval_seconds)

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
                logger.error(
                    "Yandex automatic sync failed: %s",
                    type(result).__name__,
                )

    async def sync_principal(self, principal: Principal) -> YandexSyncResponse | None:
        from fastapi import HTTPException

        from copilot_api.services.control import permit

        try:
            async with permit(
                self.session_factory, self.settings, principal.user_id, "mail_auto"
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
                    repository = PostgresDashboardRepository(session, self.semantic_hooks)
                    service = YandexMailService(
                        session,
                        repository,
                        self.imap_client_factory(),
                        self.credential_cipher
                        or CredentialCipher(self.settings.credential_encryption_key),
                        self.settings.allowed_folder_set,
                    )
                    if permissions is not None and "mail_ai" not in permissions:
                        return await service.sync(
                            principal, None, self.settings.yandex_auto_sync_batch_size
                        )
                    async with self.provider_factory() as provider:
                        workflow = AnalysisWorkflowService(
                            repository,
                            provider,
                            self.settings.gigachat_model,
                            self.settings.gigachat_requests_per_minute,
                            self.settings.gigachat_daily_request_limit,
                        )
                        result = await service.sync(
                            principal,
                            workflow,
                            self.settings.yandex_auto_sync_batch_size,
                        )
            self.failure_counts.pop(key, None)
            self.retry_after.pop(key, None)
            return result
        except asyncio.CancelledError:
            raise
        except (
            AIRequestLimitError,
            AnalysisWorkflowError,
            CredentialEncryptionError,
            GigaChatError,
            OSError,
            SQLAlchemyError,
            TimeoutError,
            YandexIMAPError,
            YandexIntegrationError,
        ):
            failures = self.failure_counts.get(key, 0) + 1
            self.failure_counts[key] = failures
            delay = min(
                self.settings.yandex_auto_sync_retry_max_seconds,
                self.settings.yandex_auto_sync_retry_base_seconds * (2 ** (failures - 1)),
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
                .where(
                    Connection.organization_id == Organization.id,
                    Connection.provider == "yandex_email",
                    Connection.provider_account_id.is_not(None),
                )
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
